const notificationDecisionUrl = "/api/decisions/notification-window";

async function renderDecisions(view) {
  let decision;
  try {
    decision = await api(notificationDecisionUrl);
  } catch (err) {
    if (err.status !== 403) throw err;
    view.append(h("h1", { text: "Decisions" }),
      h("p", { text: "The notification window is available to its recipient when signed in with their Hearth Matrix account." }));
    return;
  }

  const { settings, source, after_hours, held } = decision;
  const start = h("input", { type: "time", value: settings.start, required: true });
  const end = h("input", { type: "time", value: settings.end, required: true });
  const zone = h("input", { value: settings.zone, required: true, maxlength: 100 });
  const criteria = h("textarea", { rows: 3, required: true, maxlength: 4000 }, settings.emergency_criteria);
  const save = h("button", { type: "submit", text: "Save notification window" });
  const feedback = h("p", { role: "status" });
  const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const choices = weekdays.map((_, i) => h("input", { type: "checkbox", checked: settings.weekdays.includes(i) }));
  const form = h("form", { class: "work-form" },
    workField("Opens at", start),
    workField("Closes at", end),
    workField("IANA timezone", zone),
    h("fieldset", {}, h("legend", { text: "Days when notifications are allowed" }),
      ...weekdays.map((day, i) => h("div", {}, h("label", {}, choices[i], " " + day)))),
    workField("Emergency criteria", criteria), save, feedback);
  form.addEventListener("input", () => form.setAttribute("data-unsaved", ""));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    save.disabled = true;
    feedback.textContent = "Saving…";
    try {
      await api(notificationDecisionUrl, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start: start.value, end: end.value, zone: zone.value.trim(),
          weekdays: choices.flatMap((choice, i) => choice.checked ? [i] : []),
          emergency_criteria: criteria.value,
        }),
      });
      form.removeAttribute("data-unsaved");
      feedback.textContent = "Notification window saved.";
    } catch (err) {
      feedback.textContent = err.message;
    } finally {
      save.disabled = false;
    }
  });

  const audit = after_hours.length ? h("ul", {}, ...after_hours.map(entry =>
    h("li", {}, h("strong", { text: entry.reason }), h("div", { text: entry.sender + " · " + when(entry.sent_at) }),
      h("code", { text: entry.event_id })))) : h("p", { text: "No emergency overrides recorded." });

  const heldList = h("div");
  function appendHeld(rows) {
    if (!rows.length && !heldList.children.length) heldList.append(h("p", { text: "No held notifications." }));
    for (const row of rows) {
      heldList.append(h("details", {},
        h("summary", { text: row.sender + " · " + when(row.held_at) + (row.event_id ? " · Sent in digest" : " · Held") }),
        h("div", { class: "work-prose", text: row.body }),
        row.source_room && row.source_event ? h("a", {
          href: permalink(row.source_room, row.source_event), text: "Open shared-room message",
        }) : null));
    }
    if (rows.length === 25) {
      const more = h("button", { class: "secondary", text: "Older notifications", onClick: async () => {
        more.disabled = true;
        try {
          const older = await api(notificationDecisionUrl + "?before=" + rows[24].seq);
          more.remove();
          appendHeld(older.held);
        } catch (err) {
          more.disabled = false;
          more.textContent = "Retry loading older notifications";
        }
      } });
      heldList.append(more);
    }
  }
  appendHeld(held);
  view.append(h("h1", { text: "Decisions" }),
    section("Rad’s notification window", "All agents · Active", null,
      h("p", { text: "Hearth holds unsolicited notices outside the window and sends a private Matrix digest when it opens. Emergency overrides and replies to your own conversations can go through immediately." }),
      form,
      h("details", {}, h("summary", { text: "Source decision" }),
        h("p", { text: source.content }), h("blockquote", { text: source.source }),
        h("p", { text: "Recorded by " + source.added_by + " · " + source.created_at.slice(0, 10) }),
        h("code", { text: source.drawer_id }))),
    section("After-hours sends", "", null, audit),
    section("Held notifications", "", null, heldList));
}

VIEWS.decisions = renderDecisions;
