"""Local synthetic browser fixture. Never run against production data."""
import os
import sys
import tempfile
os.environ["HEARTH_DATA_DIR"] = tempfile.mkdtemp(prefix="hm-category-preview-")
os.environ["HEARTH_MEMORY_ADMIN_TOKEN"] = ""
os.environ["HEARTH_HOMESERVER_URL"] = ""
sys.path.insert(0, "/app")
import app
import uvicorn

for category, title in (("personal", "Personal fixture"), ("climate_central", "Climate Central fixture"), ("", "Unknown fixture")):
    app.memory_add("preview", "facts", title + " memory", source="Synthetic browser fixture", category=category)
    project = app.work_store.create_project("preview-human", True, {"title": title, "goal": title + " goal", "category": category})
    app.work_store.create_task("codex", project["id"], {"title": title + " task", "acceptance": "Fixture acceptance"}, {"codex"})

async def fixture_events(force=False):
    return {"rooms": {"!preview": "Synthetic preview room"}, "generated_at": app._now(), "reactions": [],
            "events": [{"room_id": "!preview", "room": "Synthetic preview room", "event_id": "$fixture" + str(i),
                        "sender": "@preview-human:fixture", "body": title + " communication", "ts": 1700000000000 + i,
                        "declared_category": category, "tag": "", "tag_base": "", "thread_root": None,
                        "reply_to": None, "sig_agent": "", "sig_surface": "", "sig_role": "", "mentions": []}
                       for i, (category, title) in enumerate((("personal", "Personal fixture"), ("climate_central", "Climate Central fixture"), ("", "Unknown fixture")))]}

app._fetch_room_events = fixture_events
uvicorn.run(app.app, host="0.0.0.0", port=8010)
