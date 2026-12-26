# Task List

A desktop task manager with unlimited nesting. Everything is stored in one SQLite file: tasks, rich-text notes, URLs, attachment contents, lists and settings.

## Install & run

```bash
pip install -r requirements.txt      # PySide6
python main.py                        # uses tasklist.db next to main.py
python main.py --db ~/Documents/work.db   # or any other database file
```

Python 3.9+ on Windows, macOS or Linux.

## Files

| File | Purpose |
|---|---|
| `main.py` | Main window, Active/Done tabs, keyboard & drag-drop logic |
| `widgets.py` | Task tree, inline cell editors, nullable date/priority fields |
| `dialogs.py` | Task detail screen and Settings screen |
| `db.py` | SQLite schema and all database operations |
| `focus.py` | Column filters for the Active tab (filter window and the filter bar) |
| `single.py` | Keeps to one running copy: a second click brings the open window forward |
| `cloud.py` | OneDrive location, open/close markers shared with the phone app |
| `icons/` | Feather app icon (PNG sizes, `app_icon.ico` for Windows, SVG source) |

## Using it

**Adding tasks.** Type in the box at the top and press **Enter**. The new task is added as a **peer** of the highlighted task, directly below it. **Ctrl+Enter** adds it as a **subtask** instead. If nothing is highlighted, it goes to the end of the list. New tasks take the highlighted task's Realm, and their Category defaults to *Task*. **Ctrl+Shift+N** opens the full detail form for a new task. (There are no toolbar buttons for adding, details or delete: use Enter, Ctrl+Enter, Ctrl+Shift+N, Enter/double-click and Del.)

**Editing.** Double-click a task's **name** to open its detail window; to rename it in the list, click the name and press **F2**. Double-click any other cell (or press F2) to edit it in place. Realm, Category, Verb and Status use drop-downs. Priority accepts 0.00–99.99, and dates open a calendar. NextDue and Deadline each have an optional time (24-hour hh:mm) in the box next to the date, in the detail screen and in bulk edit. To clear a date, select its text and press Delete. **Enter**, or a double-click on the Task or Info column, opens the detail screen. The detail screen opens at the size and place you last left it (remembered separately on each computer). Notes take all the spare height; URLs and Attachments are only as tall as their buttons, and their lists scroll.

**Detail screen.** Escape, Cancel or the window's ✕ closes it. If you changed anything, it first asks **Save**, **Discard** or **Keep editing**. All fields, plus:
- **Notes**: rich text with bold, italic, underline, strike, lists, colours, highlight, size and hyperlinks (Ctrl+click opens a link).
- **URLs**: unlimited entries, with 5 rows visible and a scrollbar after that. Each has an optional **Name**, shown as the link text (hover to see the address). **Add…** and **Edit…** ask for Name and URL. Add also accepts several URLs, one per line; those get no name, so use Edit to name them. Double-click opens an entry.
- **Attachments**: unlimited files, with 5 rows visible and a scrollbar after that. Add a file with **Add…** or by dragging it in. Files are stored inside the database. Use Open or Save As to get them back out. **Name…** gives an attachment a meaningful name, shown as the link text instead of the file name. The file name is kept, so Open still uses the right program.
- Each section is at least 100 characters wide, and the splitter bars let you resize them.

**Columns:** Realm, Priority, Category, Task, Verb, NextDue, Deadline, Status, Assigned, Info. The Category is indented to match the task's nesting level, so subtasks and subprojects stand out.

**Right-click menu.** Select one or more tasks (Ctrl/Shift+click) and right-click to change them all at once:
- **Set Verb**, **Set Category**, **Set Status**: pick from your lists, or *(Clear)*.
- **Move to Realm**: sets the Realm of the selected tasks *and all their subtasks*.
- **Set Priority**: 1, 2, 3, 4, 5, 10, 20, 50, 99, *Other…* or *(Clear)*.
- **Set NextDue**, **Set Deadline**: Today, Tomorrow, In 2/3 days, Next Monday, In 1/2 weeks, In 1 month, *Pick a date…* or *(Clear)*, plus *Set time…* and *Clear time*. Changing the date keeps the time; clearing the date clears the time too. A time is only set on tasks that have a date.

A tick shows the current value when all selected tasks share it. Right-clicking a task outside the selection acts on that task alone.

**Editing several tasks at once.** Select two or more tasks and press **Enter** or **F2**. A form opens with Realm, Category, Verb, Priority, NextDue, Deadline and Assigned. A field shows its value when all the selected tasks share it, or *(mixed)* when they differ. Only the fields you change are saved, to every selected task; the rest keep each task's own value. Use ✕ to clear a date on all of them. Changing Realm also changes it on their subtasks. Task name, notes, URLs and attachments aren't in this form, because they belong to each task. With a single task selected, Enter still opens its detail screen.

**Info column.** 📝 n = lines of notes, 🔗 n = URLs, 📎 n = attachments.

The labels changed in this version, but the database columns did not (`context`, `followup`, `complete_by`, `assigned_to`), so existing databases and the phone app keep working.

**Link names (database change).** Names for URLs and attachments are stored in a new `title` column in the `urls` and `attachments` tables. Either app adds it on open.

**Status (database change).** Status is stored in a new `status` column. Either app adds it, and the starting Statuses list, the first time it opens an older database. A list you empty on purpose stays empty.

**Times (database change).** The times are stored in two new columns, `followup_time` and `complete_by_time` (`HH:MM`, blank when none). Whichever app (desktop or phone) opens an older database first adds them automatically. Older app versions ignore them. Update both apps so the times show everywhere.

**Reorganising (Active tab)**

| Key / action | Effect |
|---|---|
| Ctrl+→ | Make the selected task(s) subtasks of the task above |
| Ctrl+← | Make the selected task(s) peers of their parent |
| Ctrl+↑ / Ctrl+↓ | Move the selected task(s) up / down |
| Drag onto a task | Nest the selected task(s) inside it |
| Drag between tasks | Move them to that spot |
| Ctrl/Shift+click | Select several tasks |

**Active / Done.** Ticking a task's checkbox (or pressing Space) moves it and all its subtasks to **Done**. Unticking it in Done moves it back to **Active** with all its subtasks. If its parent is still done, it returns under the nearest active parent. The Done tab lists the most recently completed tasks first.

**Custom tabs.** Besides Active and Done you can add your own tabs, e.g. **2026** or **Someday**. Every task is in exactly one tab, and moves with all its subtasks.
- **Move tasks to a tab**: select them (Ctrl/Shift+click, in any tab including Done), right-click → **Move to tab** → pick a tab, or **New tab…** to name a new one. Or **drag** them onto a tab's name.
- **Manage tabs**: right-click a tab's name → **New tab…**, **Rename…**, **Move tab left/right**, **Delete…**. Deleting a tab deletes no tasks: they go back to Active (or Done, if they're done). An empty tab stays until you delete it.
- **In a custom tab** tasks keep their done/not-done state: ticking one marks it done but it stays in the tab. Moving a task to **Active** un-ticks it; moving it to **Done** ticks it. New tasks typed while a custom tab is showing go into that tab.
- If you move a subtask on its own, it shows at the top level of its new tab, and goes back under its parent when you move it back.
- **Database change:** a new `tab` column on tasks (blank = Active/Done) and a `custom_tabs` setting with the tab names and order. Either app adds them on open, and the phone app shows the same tabs.

**Sorting.** Click a column header to sort by that column, and click it again to reverse the order. Sorting applies within each level of the tree. **Manual order** returns to your own arrangement. Ctrl+↑/↓ and drag-to-reorder switch back to manual order automatically.

**Columns.** Drag a header edge to resize a column. Widths are saved, and Settings → Columns → *Reset column widths* restores the defaults.

**Settings** (⚙ or Ctrl+,):
- *General*: application name shown in the banner, banner, dialog and notes font sizes, date format, default category.
- *Appearance*: list font and size, row padding (0 = tightest), indentation, alternate rows, row lines, strike-through for done tasks, 16 colours, and Light/Dark/Solarized presets.
- *Realms / Categories / Verbs / Statuses*: add, edit (renaming also updates existing tasks), delete and reorder. Statuses start as Draft, Open, Assigned, OnHold, Cancelled and Complete (plus blank). The phone app has the same lists, stored in the same database.
- *Columns*: reset widths or sorting.

Other shortcuts: Ctrl+N jumps to the add box, Ctrl+F jumps to the filter box, and Del deletes (after a confirmation). Overdue Deadlines are shown in red (a Deadline with a time becomes overdue once that time passes), and NextDue dates that have arrived are shown in orange.

On macOS, Ctrl+arrow keys may be taken by Mission Control. Either turn those system shortcuts off, or use ⌘+arrow, which the app also accepts.

## App icon

The window, taskbar and dialogs use the feather icon in `icons/`. To launch the app from a
desktop shortcut with the same icon:

- **Windows:** right-click the desktop → New → Shortcut. Target: `pythonw.exe "C:\path\to\tasklist\main.py"`.
  Then open the shortcut's Properties → Change Icon… and pick `icons\app_icon.ico`.
- **macOS / Linux:** point your launcher or `.desktop` file at `icons/app_icon_512.png`.

### Using your own icon
Save any square PNG (ideally 256×256 or larger, with a transparent background) as
**`icons/custom_icon.png`** and restart the app. It replaces the feather in the title bar,
taskbar, dialogs and banner. The app also creates `icons/custom_icon.ico` from it for Windows
shortcuts. Delete `custom_icon.png` to go back to the feather.

The feather glyph comes from [Feather Icons](https://feathericons.com) (MIT licence, see `icons/ICON_LICENSE.txt`).

## Using the same tasks on the phone (OneDrive)

1. **Settings → Data → Move my tasks to OneDrive…** and accept the suggested
   `OneDrive\TaskList\tasklist.db` (or pick another OneDrive folder). The app copies your tasks
   there and remembers the location, so it opens that file from then on (no `--db` needed).
2. On the phone app: **Settings → Data → Link to OneDrive file…**. In the picker, tap ☰ → **OneDrive**
   → TaskList → `tasklist.db`.

**One device at a time.** Close the desktop app before using the phone, and wait for the OneDrive
icon to show it's up to date. The phone saves to OneDrive whenever you leave the app, and fetches the
latest copy whenever you open it.

Safety checks:
- Each app records when it opens and closes the list. If the other device still has it open, you get a
  warning before continuing. Often it was closed there and OneDrive hasn't caught up yet: wait a minute
  and press **Check again**, which opens the list as soon as the "closed" record arrives. **Continue
  anyway** risks working on an older copy.
- If Windows shuts down, restarts or signs out with the app open, the app still records that it closed
  the list. (If the shutdown is cancelled, it marks the list open again a minute later.)
- If OneDrive ever keeps conflict copies (e.g. `tasklist-DESKTOP-1234.db`), the app tells you at
  start-up. You can open one via **Settings → Data → Open a different database file…**.
- The database uses a single-file journal mode, so OneDrive never syncs it half-written.

The location is saved in `~/.tasklist_config.json`. `python main.py --db PATH` still overrides it.

## Active count

The number on the Active tab counts its tasks, except those you leave out in **Settings → Active count**:
tick any Categories, Verbs or Statuses (for example a "Template" category for template projects). Tasks
with a ticked value still show in the list; they just aren't counted. By default their subtasks are left
out too (untick "Also leave out the subtasks of a left-out task" to count them). Hover over the Active tab
to see how many were left out. Renaming a value in the lists keeps it left out under its new name.
Desktop only: the phone app's count is unchanged.

## Starting the app

- While the list loads, a small "Opening Task List…" window shows that the click worked.
- Only one copy runs at a time (per Windows user). Clicking the icon again, even while it is still
  starting, doesn't open a second copy: the open window comes to the front (or flashes on the taskbar if
  Windows won't let it take focus), and the new copy closes quietly. This keeps the shared database from
  being opened twice.
- If the app crashed, the next start works normally (the old lock is ignored).
- For testing with another database side by side: `pythonw main.py --db other.db --new-instance`.

## Version number

The banner and window title show the version after the name, e.g. **My Task List - version 22.01**.
The desktop and phone apps share one numbering, so you can tell at a glance whether they have the same features:

- **The whole number** (22) is the shared feature level. It goes up when a feature ships in both apps.
  Same whole number on the desktop and the phone = same features.
- **The decimal** (.01, .02, ...) counts changes made to only one app since then, e.g. a desktop-only fix.
  The next shared feature resets it.

The number is kept in the `VERSION` file and changes together with the code. `checkout.bat` brings
it up to date like everything else.

**Newer version elsewhere.** Each app records in the shared task list the highest feature level it was
opened with. If this computer's copy is older than one the phone or another computer has used, a warning
appears when the list is opened or reloaded: run `checkout.bat` (and restart) to catch up.

## Column headers

- A darker line at the right edge of each column name marks where to drag to resize the column.
- At the right end of each column name is a small area, set off by a thin line, that shows ▲ (sorted
  ascending), ▼ (descending) or nothing. Click it to sort by that column: ascending, then descending, then
  back to your own order. In Active, clicking the **name** of Realm, Category, Verb, NextDue,
  Deadline or Assigned opens its filter instead; for the other columns, and in Done and your own tabs,
  clicking anywhere on the header sorts.

## Filters in the Active tab

In **Active** you can filter by several columns at once, and the list keeps your tree: a matching subtask still shows
under its parent tasks, indented as usual. Parents that don't match themselves are shown greyed, for
context, and are expanded so the matches are visible. Subtasks that don't match are hidden.

- Click a column name (Realm, Category, Verb, NextDue, Deadline, Assigned) to add or change a filter; the
  header shows its number in the order added (①, ②, …).
- The filter bar above the tabs (shown for Active) lists the filters; click one to change it, ✕ to
  remove it, or **Clear all**. It says how many of Active's open tasks match and how many parents are
  greyed for context.
- Inside one filter any ticked value matches; a task must match every filter. The counts next to each value
  are for the other filters. NextDue and Deadline offer: Before today (overdue), Today, Tomorrow, This week,
  Next 7 days, Next 30 days, Later than 30 days, No date, matched on each task's own dates. A filter's window
  also has Sort A→Z / Z→A.
- Your filters are saved and come back next time. Your own tabs and Done are never filtered.
- Desktop only for now (the phone app doesn't have filters yet).
- The text Filter box works together with these filters: a task must match both.

## Waits for (task dependencies)

A task can wait for one or more other tasks, in the same project or anywhere else in the list.

- In the detail window, **Waits for → Add…** opens a picker: tasks in the same project come first, and a search
  box finds anything else. Tasks that would make a loop (A waits for B, B waits for A) aren't offered.
- While anything it waits for is unfinished, the task stays **in its place, greyed, with a 🔒 in Info**. Hover
  over Info to see what it waits for; a task others wait on shows "Blocks n task(s)" there and in its detail window.
- It unlocks by itself when the last one is ticked done. Ticking a **repeating** task counts as finishing it.
  Deleting a task removes its links.
- Click the **Info** column name to filter the Active tab on **Ready** or **Blocked**.
- **Several at once (version 26):** select tasks and press Enter / F2. In the multi-edit window, **Waits for →
  Add to all…** makes every selected task wait for the tasks you tick; **Remove from all…** lists their links
  ("2 of 3 wait for it") and takes the ticked ones off all of them.
- Links are stored in the shared database (table `task_waits`), so the phone app (version 25) shows them too.
  The rules are in `deps.py`, tested with `tests/waits_cases.json`, which the phone app's tests use as well.

## Repeating tasks

Give a task a repeat and ticking it done moves its NextDue to the next date instead of moving it to Done.

- **Set it:** right-click a task → **Repeat** → pick a choice (Daily, Every weekday, Weekly on Tue,
  Monthly on the 15th, Monthly on the 2nd Tue, Yearly…) or **Custom…** (every N days/weeks/months/years,
  chosen weekdays, a day of the month or "the 2nd Tuesday"/"the last Friday"). Or use the **Repeat** button
  in the task's details. A task without a NextDue gets the first date of the repeat.
- **Tick it:** NextDue jumps to the next date after today (missed dates are skipped, so you never tick
  it five times to catch up). A Deadline moves by the same number of days. Its subtasks are un-ticked,
  ready for next time. The status bar shows the new date, and the details show when it was last done.
- **From the due date or from when done:** by default the dates follow the NextDue (a bill due on the 15th
  stays on the 15th even if paid on the 17th). Tick "Count from when I tick it done" for chores like
  "every 4 weeks".
- **Skip once:** right-click → Repeat → **Skip to the next date** (not counted as done).
- **Stop:** right-click → Repeat → **Stop repeating**; then a tick moves it to Done as usual.
- Repeating tasks show **↻** before their NextDue (hover for the rule).
- The rule is stored in the shared database (column `recur`), so the phone app shows and uses the same repeat.

## Dates from subtasks

A task with subtasks but no NextDue or Deadline of its own shows one worked out from its subtasks:

- **NextDue:** the earliest NextDue among its not-done subtasks (at any depth).
- **Deadline:** the latest Deadline among its not-done subtasks.
- These show in grey *italics* (hover for an explanation) and are never saved. Sorting and the overdue
  colours use them. Type a date on the parent and that date is used instead.
- Choose **Earliest**, **Latest** or **None** for each in Settings → General. The phone app has the same
  settings, set separately.

## Sync status and the new-task marker

**Sync status** (right of the banner, updated every 15 seconds; click for details):
- **☁ OneDrive ✓**: the list is in your OneDrive folder and OneDrive uploads every change.
- **⚠ Changed on Phone (…)**: another device saved the list while it was open here. Click **Reload now**.
- **⚠ Open on …**: another computer has the list open.
- **⚠ OneDrive conflict copy**: OneDrive kept an extra copy after changes in two places.
- **💻 Local only**: the list isn't shared. Use Settings → Data → Move my tasks to OneDrive.

**New-task marker**: the task that new tasks will be added after has a small **▶** in front of it, and
the line under the toolbar names it. Ctrl+Enter adds the new task inside it instead. Click empty
space in the list (so nothing is selected) to add at the end.
