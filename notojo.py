from notion_utils import REQUEST_TIMEOUT, notion_session, query_notion_database

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv


def log(msg):
    """Log a normal message with timestamp to stdout."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {msg}")


def log_error(msg):
    """Log an error message with timestamp to stderr."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {msg}", file=sys.stderr)


# Notion fetch failures seen during this run. Query helpers return empty
# results on error, so main() checks this to tell "nothing to do" apart
# from "couldn't reach Notion".
NOTION_ERRORS = []


def log_notion_error(msg):
    """Log a Notion fetch failure and remember it for this run."""
    NOTION_ERRORS.append(msg)
    log_error(msg)


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# NOTION variables
NOTION_SECRET = os.environ.get("NOTION_SECRET")
NOTION_ACTION_DATABASE_ID = os.environ.get("NOTION_ACTION_DATABASE_ID")
NOTION_PROJECTS_DATABASE_ID = os.environ.get("NOTION_PROJECTS_DATABASE_ID")
NOTION_CONTACTS_DATABASE_ID = os.environ.get("NOTION_CONTACTS_DATABASE_ID")
NOTION_INTERACTIONS_DATABASE_ID = os.environ.get("NOTION_INTERACTIONS_DATABASE_ID")
NOTION_ACTION_ZONE_PAGE_ID = os.environ.get("NOTION_ACTION_ZONE_PAGE_ID")

NOTION_API_URL = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# JOPLIN variables
JOPLIN_TOKEN = os.environ.get("JOPLIN_TOKEN")
JOPLIN_BASE_URL = os.environ.get("JOPLIN_BASE_URL", "http://127.0.0.1:41184")
JOPLIN_TODO_FOLDER_ID = "9bd030cb7cda47a5beac41da29a149db"

REQUIRED_VARS = [
    "NOTION_SECRET",
    "NOTION_ACTION_DATABASE_ID",
    "NOTION_PROJECTS_DATABASE_ID",
    "JOPLIN_TOKEN",
    "NOTION_CONTACTS_DATABASE_ID",
    "NOTION_INTERACTIONS_DATABASE_ID",
    "NOTION_ACTION_ZONE_PAGE_ID",
]

missing = [v for v in REQUIRED_VARS if not os.environ.get(v)]

if missing:
    log_error("❌ Missing required environment variables:")
    for v in missing:
        log_error(f"   - {v}")
    sys.exit(1)


# --------------------
# Notion query helpers
# --------------------


def query_notion_actions():
    """Query Notion for actions that are NOT done and due today or earlier."""
    today_iso = datetime.now(timezone.utc).date().isoformat()

    payload = {
        "filter": {
            "and": [
                {"property": "Done", "checkbox": {"equals": False}},
                {"property": "Waiting", "checkbox": {"equals": False}},
                {"property": "Do Date", "date": {"on_or_before": today_iso}},
            ]
        }
    }

    try:
        data = query_notion_database(NOTION_ACTION_DATABASE_ID, payload)
        return data.get("results", [])
    except Exception as e:
        log_notion_error(f"❌ Error querying Notion database for pending actions:\n{e}\n")
        return []


def unscheduled_count():
    """Query Notion for actions that are NOT scheduled (no Do Date)."""
    payload = {
        "filter": {
            "and": [
                {"property": "Done", "checkbox": {"equals": False}},
                {"property": "Waiting", "checkbox": {"equals": False}},
                {"property": "Do Date", "date": {"is_empty": True}},
            ]
        }
    }

    try:
        data = query_notion_database(NOTION_ACTION_DATABASE_ID, payload)
        return len(data.get("results", []))
    except Exception as e:
        log_notion_error(f"❌ Error querying Notion database for unscheduled actions:\n{e}\n")
        return 0


def query_notion_waiting():
    """Query Notion for actions that are NOT done and ARE marked as Waiting."""
    today_iso = datetime.now(timezone.utc).date().isoformat()

    payload = {
        "filter": {
            "and": [
                {"property": "Done", "checkbox": {"equals": False}},
                {"property": "Waiting", "checkbox": {"equals": True}},
                {"property": "Do Date", "date": {"on_or_before": today_iso}},
            ]
        }
    }

    try:
        data = query_notion_database(NOTION_ACTION_DATABASE_ID, payload)
        return data.get("results", [])
    except Exception as e:
        log_notion_error(f"❌ Error querying Notion database for waiting items:\n{e}\n")
        return []


def query_stalled_projects():
    """Finds 'In Progress' projects that have zero 'Next Step' actions.

    Returns (stalled, unchecked): unchecked lists projects whose check
    failed. After a network failure the remaining projects are not tried,
    so an outage costs one timeout instead of one per project.
    """
    project_payload = {
        "filter": {
            "property": "Project Status",
            "select": {"equals": "In Progress"}
        }
    }
    
    try:
        projects = query_notion_database(NOTION_PROJECTS_DATABASE_ID, project_payload).get("results", [])
    except Exception as e:
        log_notion_error(f"❌ Error querying Projects database: {e}")
        return [], []

    stalled_projects = []
    unchecked_projects = []
    network_down = False

    for project in projects:
        project_id = project["id"]
        name_prop = project["properties"]["Name"]["title"]
        project_name = "".join([t["plain_text"] for t in name_prop]) if name_prop else "Untitled Project"

        if network_down:
            unchecked_projects.append(project_name)
            continue

        action_payload = {
            "filter": {
                "and": [
                    {"property": "Projects", "relation": {"contains": project_id}},
                    {"property": "Next Step", "checkbox": {"equals": True}},
                    {"property": "Done", "checkbox": {"equals": False}}
                ]
            },
            "page_size": 1
        }
        
        try:
            actions = query_notion_database(NOTION_ACTION_DATABASE_ID, action_payload).get("results", [])
            if not actions:
                stalled_projects.append(project_name)
        except Exception as e:
            log_notion_error(f"❌ Error checking actions for project {project_name}: {e}")
            unchecked_projects.append(project_name)
            if isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
                network_down = True

    return stalled_projects, unchecked_projects

def count_contacts_needing_review():
    """Count Contacts with Needs Review == true."""
    payload = {
        "filter": {
            "property": "Needs Review",
            "checkbox": {"equals": True},
        }
    }

    try:
        data = query_notion_database(NOTION_CONTACTS_DATABASE_ID, payload)
        return len(data.get("results", []))
    except Exception as e:
        log_notion_error(f"❌ Error querying Contacts needing review:\n{e}\n")
        return 0


def count_interactions_project_review():
    """Count Interactions with Project Review == true."""
    payload = {
        "filter": {
            "property": "Project Review",
            "checkbox": {"equals": True},
        }
    }

    try:
        data = query_notion_database(NOTION_INTERACTIONS_DATABASE_ID, payload)
        return len(data.get("results", []))
    except Exception as e:
        log_notion_error(f"❌ Error querying Interactions for project review:\n{e}\n")
        return 0


def get_weekly_goals_markdown():
    """Fetch Weekly Goals from the Action Zone page."""
    headers = {
        "Authorization": f"Bearer {NOTION_SECRET}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }

    url = f"{NOTION_API_URL}/blocks/{NOTION_ACTION_ZONE_PAGE_ID}/children"

    try:
        resp = notion_session.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        log_notion_error(f"❌ Error fetching Action Zone blocks:\n{e}\n")
        return None

    blocks = data.get("results", [])
    weekly_toggle_block = None

    for block in blocks:
        btype = block.get("type")
        if btype in {"toggle_heading_1", "heading_1"}:
            rich = block[btype]["rich_text"]
            text = "".join([r.get("plain_text", "") for r in rich]).strip()
            if text.lower() == "weekly goals":
                weekly_toggle_block = block
                break

    if weekly_toggle_block is None:
        return None

    block_id = weekly_toggle_block["id"]
    child_url = f"{NOTION_API_URL}/blocks/{block_id}/children"

    try:
        resp = notion_session.get(child_url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        child_data = resp.json()
    except Exception as e:
        log_notion_error(f"❌ Error fetching Weekly Goals child blocks:\n{e}\n")
        return None

    child_blocks = child_data.get("results", [])
    items = []

    for block in child_blocks:
        if block.get("type") == "bulleted_list_item":
            rich = block["bulleted_list_item"]["rich_text"]
            text = "".join([r.get("plain_text", "") for r in rich]).strip()
            if text:
                items.append(f"- {text}")

    if not items:
        return None

    lines = ["Weekly Goals", ""]
    lines.extend(items)
    return "\n".join(lines)


# --------------------
# Formatting helpers
# --------------------


def extract_action_names(results):
    """Extract the 'Name' (title) property from each result."""
    actions = []

    for page in results:
        props = page.get("properties", {})
        name_prop = props.get("Name")

        if not name_prop:
            continue

        if name_prop["type"] == "title":
            title_parts = name_prop["title"]
            if title_parts:
                actions.append(title_parts[0]["plain_text"])

    return actions


def build_checklist_section(title: str, actions):
    """Build markdown checklist text from action names."""
    empty_text = {
        "Pending Actions": "No pending actions.",
        "Awaiting Responses": "No items awaiting responses.",
    }.get(title, f"No {title.lower()}.")

    if not actions:
        return f"{title}:\n\n_{empty_text}_"

    lines = [f"{title}:", ""]
    for a in actions:
        lines.append(f"- [ ] {a}")

    return "\n".join(lines)


# --------------------
# Joplin integration
# --------------------


# Joplin is local, but can be slow while it syncs. A longer read timeout
# avoids giving up on a note it is about to save.
JOPLIN_TIMEOUT = (10, 120)


def find_joplin_note(title: str):
    """Return the id of a note in the to-do folder with this title, or None."""
    url = f"{JOPLIN_BASE_URL}/folders/{JOPLIN_TODO_FOLDER_ID}/notes"
    params = {
        "token": JOPLIN_TOKEN,
        "fields": "id,title",
        "order_by": "created_time",
        "order_dir": "DESC",
        "limit": 50,
    }
    try:
        resp = requests.get(url, params=params, timeout=JOPLIN_TIMEOUT)
        resp.raise_for_status()
        for note in resp.json().get("items", []):
            if note.get("title") == title:
                return note.get("id")
    except Exception as e:
        log_error(f"❌ Error checking Joplin for an existing note: {redact_joplin_token(str(e))}")
    return None


def create_joplin_note(title: str, body: str):
    """Create the note unless one with this title exists. Returns its id or None."""
    existing_id = find_joplin_note(title)
    if existing_id:
        log(f"ℹ️ Joplin note '{title}' already exists (id: {existing_id}); not creating another.")
        return existing_id

    notes_url = f"{JOPLIN_BASE_URL}/notes"
    params = {"token": JOPLIN_TOKEN}
    payload = {
        "title": title,
        "body": body,
        "parent_id": JOPLIN_TODO_FOLDER_ID,
    }

    try:
        resp = requests.post(notes_url, params=params, json=payload, timeout=JOPLIN_TIMEOUT)
        resp.raise_for_status()
        note_id = resp.json().get("id")
        if not note_id:
            log_error("❌ Joplin did not return an id for the new note.")
            return None
        log(f"✅ Created Joplin note with id: {note_id}")
        return note_id
    except requests.exceptions.Timeout:
        # Joplin may have saved the note without answering in time.
        note_id = find_joplin_note(title)
        if note_id:
            log(f"✅ Created Joplin note with id: {note_id} (confirmed after a slow reply)")
            return note_id
        log_error("❌ Timed out creating Joplin note.")
        return None
    except Exception as e:
        # Joplin's API only accepts the token as a URL query parameter, and
        # requests includes the full URL in HTTPError / ConnectionError
        # messages. Redact it so the token never lands in the launchd logs.
        log_error(f"❌ Error creating Joplin note: {redact_joplin_token(str(e))}")
        return None


def redact_joplin_token(text: str) -> str:
    """Replace any occurrence of the Joplin token in text with a placeholder."""
    if JOPLIN_TOKEN:
        text = text.replace(JOPLIN_TOKEN, "<redacted>")
    return text


# --------------------
# Main
# --------------------


def main():
    weekly_goals_md = get_weekly_goals_markdown()

    pending_results = query_notion_actions()
    pending_actions = extract_action_names(pending_results)

    waiting_results = query_notion_waiting()
    waiting_actions = extract_action_names(waiting_results)

    stalled_projects, unchecked_projects = query_stalled_projects()
    unscheduled = unscheduled_count()

    contacts_needing_review = count_contacts_needing_review()
    interactions_project_review = count_interactions_project_review()

    if (
        not weekly_goals_md
        and not pending_actions
        and not waiting_actions
        and not stalled_projects
        and unscheduled == 0
        and contacts_needing_review == 0
        and interactions_project_review == 0
    ):
        if NOTION_ERRORS:
            log_error(
                f"❌ Could not fetch data from Notion ({len(NOTION_ERRORS)} error(s)); "
                "no Joplin note created."
            )
            sys.exit(1)
        log("ℹ️ No actions or CRM items to send to Joplin today.")
        return

    sections = []

    if NOTION_ERRORS:
        sections.append(
            "⚠️ _Some Notion data could not be fetched, so this note may be "
            "incomplete. See logs/notojo.err.log._"
        )
        sections.append("---")

    if weekly_goals_md:
        sections.append(weekly_goals_md)
        sections.append("---")

    pending_section = build_checklist_section("Pending Actions", pending_actions)
    if pending_section:
        sections.append(pending_section)

    waiting_section = build_checklist_section("Awaiting Responses", waiting_actions)
    if waiting_section:
        if pending_section:
            sections.append("---")
        sections.append(waiting_section)

    if stalled_projects:
        sections.append("---")
        sections.append("🚨 **Stalled Projects** (No Next Step):")
        for p in stalled_projects:
            sections.append(f"- {p}")

    if unchecked_projects:
        sections.append("---")
        sections.append("⚠️ **Projects not checked for a Next Step** (Notion error):")
        for p in unchecked_projects:
            sections.append(f"- {p}")

    if unscheduled > 0:
        sections.append("---")
        sections.append("&nbsp;")
        sections.append(
            f"Unscheduled actions in Notion (no Do Date): **{unscheduled}**"
        )

    if contacts_needing_review > 0 or interactions_project_review > 0:
        sections.append("---")
        sections.append("CRM Review")
        if contacts_needing_review > 0:
            sections.append(f"- Contacts needing review: **{contacts_needing_review}**")
        if interactions_project_review > 0:
            sections.append(
                f"- Interactions marked for project review: "
                f"**{interactions_project_review}**"
            )

    checklist_text = "\n\n".join(sections)

    today_str = datetime.now().strftime("%d-%m-%Y")
    title = f"Notion To Dos – {today_str}"
    note_id = create_joplin_note(title, checklist_text)
    if not note_id:
        log_error("❌ notojo.py finished without a Joplin note.")
        sys.exit(1)

    if NOTION_ERRORS:
        log("⚠️ notojo.py synced to Joplin, but some Notion data was missing.")
    else:
        log("✅ notojo.py completed successfully and synced to Joplin.")


if __name__ == "__main__":
    main()