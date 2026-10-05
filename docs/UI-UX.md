# UI/UX Design

**Product:** HELP-me-BUNK (working name)
**Status:** Draft v1, 2 Oct 2026
**Related:** [PRD](PRD.md) · [SRS](SRS.md) · [Architecture](ARCHITECTURE.md)

Two interfaces share one design language. **Telegram** is for daily answers. **The web app** is for setup, settings and a fuller view. Every number shown in either comes from the API; neither computes attendance.

---

## 1. Design principles

1. **Answer first.** The first line of every screen and message answers the question: safe or not, how many.
2. **One tap.** Every daily action is a button. Typing is optional.
3. **Honest data.** Always show when data was updated. Never show stale data as current.
4. **Status in words, not just colour.** Every status has a text label: `OK`, `EDGE`, `BELOW`.
5. **Calm.** No streaks, badges or gamification. The app helps students plan; it doesn't push them to skip.
6. **Mobile first.** Most web visits are on phones between classes.

**Copy note:** the bot command stays `/bunk` (students' own word). Web copy uses "skip" and "plan".

**Estimates in copy (D-10):** every number based on remaining classes (classes left, skips left this semester, recovery before semester end, plan days beyond the published week) is an estimate. The web and the bot always say "about" ("about 12 classes left"), and pages show "Estimated from your weekly timetable" once.

**Target in copy:** `{target}%` means the user's `target_pct` (default 75). Copy never hard-codes 75%. The only exceptions are the Settings helper text "Your college rule is 75%." and the public landing page, which has no user target.

## 2. User journeys

### 2.1 First-time setup (web, about 3 minutes)

```mermaid
flowchart LR
  A[Landing] --> B[Register]
  B --> C[Onboarding 1:<br/>How it works + privacy]
  C --> D[Onboarding 2:<br/>Link ERP + consent]
  D --> E{Link job}
  E -->|succeeded| F[Onboarding 3:<br/>Connect Telegram]
  E -->|ERP_AUTH_INVALID or ERP down| D
  F --> H[Dashboard]
  F -->|Skip for now| H
```

### 2.2 Daily use (Telegram, under 10 seconds)

Open chat → tap **Status** or type "can I bunk OS today" → read the answer → done.

### 2.3 Recovery

Alert arrives ("OS dropped below {target}%") → tap **Semester** → see classes needed and whether it's still reachable → attend.

### 2.4 Token expired ([token_only] mode)

Bot: "Your ERP session expired" with a **Refresh on web** button → web opens a password modal → refresh → bot sends "Updated".

## 3. Navigation

**Web routes**

| Route | Screen | Auth |
| --- | --- | --- |
| `/` | Landing | Public (redirects to `/dashboard` if logged in) |
| `/login`, `/register` | Auth | Public |
| `/forgot`, `/reset?token=` | Password reset | Public |
| `/onboarding` | Setup wizard | Student without a linked ERP |
| `/dashboard` | Dashboard | Student |
| `/subjects/:id` | Subject detail | Student |
| `/plan` | Leave planner | Student |
| `/settings` | Settings | Student |
| `/privacy` | Privacy notice | Public |
| `/admin` | Health | Admin |

**Layout**

- Mobile (< 768 px): bottom tab bar with **Home**, **Plan**, **Settings** (icon + label, 56 px tall).
- Desktop (≥ 768 px): top bar with the same three items; content max-width 960 px, centred.
- A student without a linked ERP is always redirected to `/onboarding`.

## 4. Screens

### 4.1 Landing

One screen: product name, one-line value ("Know which classes you can skip and still stay above 75%"), a sample `/status` card (static illustration), **Get started** and **Log in** buttons, and a link to the privacy notice.

### 4.2 Register / Log in / Forgot / Reset

Single-column forms, max-width 400 px.

| Form | Fields | Primary action |
| --- | --- | --- |
| Register | Username, Email, Password, Confirm password | Create account |
| Log in | Username, Password | Log in |
| Forgot | Email | Send reset link (always shows "If that email exists, we've sent a link.") |
| Reset | New password, Confirm | Set password |

Validation messages appear under the field on blur and on submit (section 9).

### 4.3 Onboarding wizard

A 3-step progress indicator at the top ("1 of 3").

1. **How it works.** Three short points: we read your attendance and calendar from the ERP; we compute safe skips per subject; you get answers in Telegram. A privacy summary box: what we store, what we don't (no marks, fees or results; [token_only] "we don't keep your ERP password"), how to delete. Button: **Continue**.
2. **Link ERP.** Fields: ERP username, ERP password (show/hide toggle). A consent checkbox: "I agree that HELP-me-BUNK may sign in to the ERP on my behalf to read my attendance and class calendar, as described in the privacy notice." The **Link ERP** button stays disabled until the box is ticked. After submit, a progress panel shows steps that tick as the job runs: "Signing in to the ERP" → "Reading attendance" → "Reading your class calendar" → "Done". Polls `GET /sync/{job_id}` every 2 s, up to 150 s (one 30 s retry plus ERP timeouts can exceed 90 s). If the job fails because the ERP is down (`ERP_UNAVAILABLE`, `ERP_RATE_LIMITED`, `CIRCUIT_OPEN`; link jobs retry once after 30 s first), the step shows "The college ERP isn't responding. Try again in a few minutes." and stays on step 2. Nothing is saved.
3. **Connect Telegram.** On mobile, a full-width **Open Telegram** button (deep link). On desktop, the button plus a QR code of the same link (`qrcode.react`). Text: "This link works once and expires in 10 minutes." Waits for the link (poll `GET /me` every 3 s) and then shows "Connected as @username". Secondary: **Skip for now**.

### 4.4 Dashboard

Top to bottom:

1. **Freshness bar.** "Updated 10:30 AM · Refresh". States: syncing ("Syncing…" + spinner), stale (amber: "Data is 7 hours old"), ERP down (red banner: "The college ERP isn't responding. Showing your last saved data."), session expired ([token_only]: "Enter your ERP password to refresh" + button).
2. **Summary.** "2 subjects need attention" (or "All subjects on track") and overall % in small text labelled "Overall (for information)".
3. **Today strip.** Horizontally scrolling chips for today's classes in time order: time, subject short name, and **Safe to skip** or **Attend**. Holiday: one chip "Holiday". No classes: "No classes today".
4. **Subjects.** One card per subject, sorted BELOW, EDGE, OK, NO_CLASSES, then name.

**Subject card**

```
┌──────────────────────────────────────────┐
│ Operating Systems            BELOW       │
│ CS501                                    │
│ 74.3%                        26 of 35    │
│ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░|░░░░░░░░    │  ← bar with target marker
│ Attend 1 more to get back to {target}%   │
└──────────────────────────────────────────┘
```

- The action line reads "Can skip 3", "No skips left", "Attend N more to get back to {target}%" or "No classes yet".
- The whole card is a link to the subject detail.

### 4.5 Subject detail

- Header: name, code, status chip.
- Big %, "26 of 35 attended", action line.
- **Simulate:** a stepper "Skip next [1] class(es)" from 1 to min(10, R), where R is the estimated classes left this semester (SRS BR-08, BR-10); hidden when R is 0, and 1–10 when R is unknown (subject not on the calendar) → shows "After: 72.2% · BELOW · attend 4 to recover". Calls `POST /attendance/simulate` (debounced 300 ms).
- **This semester:** "About 12 classes left · you can skip about 2 more" or "Even attending every remaining class leaves you below {target}%", with "Estimated from your weekly timetable" in small text. When there is no projection: "Semester dates not set yet." or "Not enough timetable data yet."
- **Upcoming classes:** next 7 days from the calendar.
- **History:** a small inline-SVG line of daily % for the semester with the target line.

### 4.6 Plan (leave planner)

- Quick chips: **Today**, **Tomorrow**, **Next 3 days**, **This week**, **Custom** (date range picker, max 31 days, within the semester).
- Results table, one row per affected subject:

| Subject | Classes missed | Now | After | Status after | To recover |
| --- | --- | --- | --- | --- | --- |
| OS | 2 | 74.3% | 70.3% | BELOW | Attend 7 |

- A summary line on top from the API's `summary`: "Safe: {stay_ok} of {total_affected} subjects stay above {target}%."
- Subjects in the API's `unaffected` list are shown below as "Not affected". The web app displays these counts and lists; it never computes them.
- If recovery isn't possible before semester end, the row says so in words.

### 4.7 Settings

| Section | Contents |
| --- | --- |
| Profile | Username (read-only), email |
| Attendance target | Stepper 50–95, default 75, helper text "Your college rule is 75%." |
| ERP | Status (Linked · last synced 10:30 AM, or Needs re-link), **Refresh from ERP** ([token_only], opens password modal), **Unlink** (confirmation dialog) |
| Telegram | **Connect** or "Connected", toggles: Alerts, Morning briefing (07:30), **Disconnect** |
| Your data | **Download my data** (JSON), **Delete account** (dialog asking for the password, explaining what is deleted and when) |
| Session | **Log out** |

### 4.8 Privacy notice

Plain language, one page: what we collect, why, where it's stored, retention (from SRS 6.4), who can see it (nobody but you; the admin sees only totals), how to export and delete, contact, and the date of the last update.

### 4.9 Admin

Two sections on `/admin`. No per-user data anywhere on the page.

**Health.** Four stat tiles (queue depth, sync success rate in the last hour, circuit state, linked users), a table of job failures by error code for the last hour, and the time of the last `ERP_SCHEMA_CHANGED`.

**Academic terms** (SRS OPS-05…OPS-07, A-35). Helper text: "Enter dates from the college's official academic calendar, once per semester."

- **Terms table:** semester, starts on, last working day, notes, number of term holidays, and whether the term is current. Edit and Delete per row. Delete uses a confirmation dialog naming the term and its holidays.
- **Add/edit term form:**
  - Fields: Semester (`Stepper` 1–12), Starts on (date), Last working day (date), Notes (optional, up to 500 characters).
  - Primary action: **Save term**.
  - Errors:
    - "The last working day can't be before the start." (422)
    - "This semester already has a term on these dates." (409 `TERM_CONFLICT`)
- **Term holidays (optional),** per term: a list of date and name, with Remove on each. An add row with Date (limited to the term's dates) and Name (1–100 characters), and **Add holiday**. Helper text: "Only holidays or exam days the ERP calendar doesn't show."

## 5. Interaction details

- **Refresh** button: disabled with a countdown during the 10-minute cooldown ("Refresh in 7 min").
- **Sync progress:** the freshness bar shows "Syncing…"; on success, TanStack Query invalidates attendance and calendar queries and a toast says "Updated". On failure, the bar shows the mapped message (section 8).
- **Polling:** job status every 2 s while a job is active; no background polling otherwise.
- **Optimistic UI:** none for data (numbers only come from the server). Toggles in Settings update optimistically and roll back on error.
- **Destructive actions** (unlink ERP, disconnect Telegram, delete account) always use a confirmation dialog naming exactly what will be deleted.
- **Toasts:** bottom-centre on mobile, bottom-right on desktop, 4 s, `role="status"`.

## 6. Telegram bot UX

### 6.1 Persistent menu (reply keyboard, shown under every message)

```
[ 📊 Status ] [ 📅 Today    ]
[ 🎯 Bunk   ] [ 🗓 Plan     ]
[ 📈 Semester ] [ 🔄 Sync   ]
```

Button labels are understood by the parser exactly like the commands.

### 6.2 Message templates

Messages use Telegram HTML parse mode. Tables use `<pre>` for alignment. Every data message starts with the answer. `/status`, alerts and the morning briefing show the update time (SRS BOT-06, BOT-18); any data message built from stale data starts with the stale warning below.

**`/status`**

```
Attendance · updated 10:30 AM

🔴 BELOW  OS      74.3%  26/35  attend 1 more
🟡 EDGE   Maths   76.7%  23/30  no skips left
🟢 OK     DBMS    82.1%  32/39  can skip 3

Overall 77.9% (for information only)
```

Stale data adds a first line: `⚠️ This data is 7 hours old. Tap 🔄 Sync to refresh.`

**`/today`**

```
Today · Mon 5 Oct

09:00  DBMS        ✅ safe to skip
11:00  OS          ❌ attend (below {target}%)
14:00  Maths lab   ❌ attend (no skips left)
```

Holiday: `No classes today: Gandhi Jayanti.` No classes: `No classes today.`

**`/bunk`** → inline buttons with the student's subjects (two per row) → result:

```
✅ Safe to skip DBMS.
82.1% → 80.0% (32/40)
You can still skip 2 more after this.
```

```
❌ Not safe to skip OS. It's already below {target}%.
74.3% → 72.2% (26/36)
You'd then need to attend the next 4 OS classes to get back to {target}%.
```

Each result has inline buttons: **[Tomorrow's classes] [Another subject]**.

**Free text** "can I bunk OS and DBMS tomorrow" → one block per subject in the same format, covering all of that subject's classes tomorrow.

**`/plan`** → inline buttons **[Today] [Tomorrow] [Next 3 days] [This week] [Pick dates]**. "Pick dates" replies "Send dates like `10-10 to 12-10`." Result:

```
Plan: Thu 8 Oct – Sat 10 Oct
3 of 5 subjects stay above {target}%.

🟢 DBMS   miss 2  82.1% → 78.0%  OK
🔴 OS     miss 2  74.3% → 70.3%  attend 7 after
...
```

The "3 of 5" line comes from the API's `summary` (SRS ATT-03).

**`/semester`**

```
Until semester end (15 Dec) · estimated from your weekly timetable

DBMS    about 18 classes left · can skip about 7
OS      about 12 classes left · can skip about 2
Physics about 3 classes left  · ⚠️ can't reach {target}% even attending all
```

With no projection, the reply is only `Semester dates not set yet.` or `Not enough timetable data yet.`

**`/sync`** → `🔄 Syncing… I'll message you when it's done.` Then: `Updated 10:42 AM. Changed: OS 74.3% → 75.0%.` with an inline **[Status]** button. On failure, the section 8 message.

**Alert**

```
🔴 OS dropped below {target}% (74.3%, 26/35).
Attend the next 1 OS class to get back above {target}%.
Updated 10:30 AM.
```

```
🟡 No skips left in Maths (76.7%, 23/30).
Missing the next class takes you below {target}%.
Updated 10:30 AM.
```

**Morning briefing** (07:30 on class days): `Good morning. Data updated 7:12 PM yesterday.` followed by the `/today` block.

**`/settings`** (SRS BOT-19)

```
Settings

Alerts: on
Morning briefing (07:30): off
```

Inline buttons: **[Turn alerts off] [Turn briefing on]** (labels follow the current state) and **[Disconnect Telegram]**. Tapping a toggle edits the message in place.

Disconnect asks first: `Disconnect Telegram? You'll stop getting messages here until you connect again from the web app.` with **[Yes, disconnect] [Cancel]**. After confirming: `Disconnected. To connect again: web app → Settings → Connect Telegram.`

**Unlinked chat:** `Hi! To use this bot, link it from the web app: Settings → Connect Telegram. <web URL>`

**Not understood:** `I didn't get that. Try "can I bunk OS today", or tap a button below.`

**Ambiguous subject:** `Which one did you mean?` + buttons for the matches.

**Password warning** (BOT-13): `⚠️ It looks like you sent a password. Please delete that message. I never need your password here.`

### 6.3 Bot rules

- Replies stay under 25 lines; long lists are split by status.
- Subject names use short forms: course acronym if the name is longer than 10 characters.
- Inline buttons expire after 24 hours ("This button has expired, tap Status").
- Quiet hours 22:00–07:00 IST (SRS BOT-20): alerts and briefings wait until 07:00; direct replies and the results of syncs the user asked for are sent at once.

## 7. Components (web)

| Component | Notes |
| --- | --- |
| `Button` | Variants primary, secondary, danger, ghost; loading state; min height 44 px |
| `TextField`, `PasswordField` | Label above, helper and error text below, `aria-describedby` |
| `Checkbox` | Used for consent; label is clickable |
| `Stepper` | Number input with − / + buttons (target %, simulate count) |
| `DateRangePicker` | Native date inputs on mobile; min/max = semester bounds |
| `StatusChip` | Icon + text (`OK`, `EDGE`, `BELOW`, `NO CLASSES`); colour from tokens |
| `SubjectCard` | Section 4.4 |
| `ProgressBar` | Current % with a target marker; `role="meter"` with `aria-valuenow` |
| `FreshnessBar` | Normal, syncing, stale, ERP down, session expired |
| `TodayStrip` | Horizontal list; keyboard scrollable |
| `ResultsTable` | Plan results; collapses to stacked cards under 480 px |
| `Sparkline` | Inline SVG, no chart library |
| `Dialog` | Focus trapped, `Esc` closes, returns focus |
| `Toast` | `role="status"` |
| `StepIndicator` | Onboarding progress |
| `Banner` | Info, warning, error |
| `EmptyState` | Icon, one sentence, one action |
| `Skeleton` | Loading placeholders matching card shapes |

## 8. Loading, empty, error and stale states

| Situation | Web | Bot |
| --- | --- | --- |
| Loading data | Skeleton cards (no spinners for page loads) | — |
| ERP not linked | Redirect to onboarding | "Link your ERP account on the web first." + link |
| First sync running | "Getting your attendance…" with step list | "Your first sync is running. I'll message you when it's done." |
| No subjects returned | Empty state: "No subjects found for this semester yet." | Same text |
| Stale (> 6 h) | Amber freshness bar | Warning first line |
| `ERP_AUTH_INVALID` | "Your ERP password has changed. Re-link your ERP account." + button | Same + web link |
| `ERP_ACCOUNT_IN_USE` | "This ERP account is already linked to another account." | — |
| `ERP_UNAVAILABLE`, `CIRCUIT_OPEN`, `ERP_RATE_LIMITED` | "The college ERP isn't responding. Showing your last saved data. We'll retry automatically." During onboarding: "The college ERP isn't responding. Try again in a few minutes." (§4.3) | Same |
| `ERP_SESSION_EXPIRED` | "Your ERP session expired. Enter your ERP password to refresh." + modal | Same + **Refresh on web** button |
| `ERP_SCHEMA_CHANGED`, `ERP_DATA_INVALID` | "We couldn't read the ERP's data this time. Your saved data is unchanged, and we've been alerted." | Same |
| `ERP_FORBIDDEN` | "The ERP refused access. We've been alerted." | Same |
| Semester dates not set (D-09) | Semester projection and plan recovery show "Semester dates not set yet." | `/semester`: "Semester dates not set yet." |
| Not enough timetable data (under 7 days of class history, D-10) | Semester projection and plan recovery show "Not enough timetable data yet." | `/semester`: "Not enough timetable data yet." |
| `JOB_TIMEOUT` | "That took too long. Please try again in a few minutes." | Same |
| `SYNC_COOLDOWN` | Refresh disabled with countdown | "You can sync again in 7 minutes." |
| `RATE_LIMITED` | "Too many attempts. Try again in N minutes.", where N is `Retry-After` rounded up to whole minutes ("1 minute" when N is 1). The API's `message` already says this; show it as is | "Slow down a little. Try again in a bit." |
| `INTERNAL_ERROR`, network error | Banner: "Something went wrong. Please try again." + Retry | "Something went wrong on our side. Please try again." |
| Offline (browser) | Banner: "You're offline. Showing the last data loaded." | — |

## 9. Forms and validation messages

| Field | Message |
| --- | --- |
| Username taken | "That username is taken." |
| Username format | "Use 3–32 letters, numbers or underscores." |
| Email format | "Enter a valid email address." |
| Password short | "Use at least 8 characters." |
| Password breached | "This password appears in known data breaches. Choose another." |
| Password = username | "Your password can't be your username." |
| Passwords differ | "Passwords don't match." |
| Consent missing | Button disabled; helper text "Tick the box to continue." |
| ERP credentials wrong | "Wrong ERP username or password." (on the form, not a toast) |
| Date range too long | "Choose up to 31 days." |
| Date outside semester | "Pick dates between 1 Aug and 15 Dec." |

Submit buttons show a loading state and are disabled while a request is in flight. Errors keep the user's input (never clear the password field on ERP errors except after 3 failures).

## 10. Accessibility (WCAG 2.2 AA)

- Text contrast ≥ 4.5:1, large text and UI parts ≥ 3:1, in both themes (tokens below are checked).
- Every status has a text label; colour is never the only signal.
- Full keyboard use; visible focus ring (2 px, `--color-focus`, 2 px offset); logical tab order; skip-to-content link.
- Touch targets ≥ 44 × 44 px.
- Forms: labels tied to inputs, errors linked with `aria-describedby`, error summary focused on submit.
- Live regions: sync status and toasts announce with `role="status"`.
- Respect `prefers-reduced-motion` (no animated transitions).
- Pages titled "<Screen> · HELP-me-BUNK".
- Tested with axe in Playwright (zero serious violations) and one manual pass with a screen reader.

## 11. Visual design

### 11.1 Typography

- Font: Inter variable, self-hosted via `@fontsource-variable/inter` (no font CDN because of the CSP). Fallback: `system-ui, -apple-system, Segoe UI, Roboto, sans-serif`.
- All numbers use `font-variant-numeric: tabular-nums`.

| Token | Size / line height | Weight | Use |
| --- | --- | --- | --- |
| `text-display` | 40 / 44 | 700 | Big % on subject detail |
| `text-h1` | 24 / 32 | 700 | Page titles |
| `text-h2` | 18 / 26 | 600 | Section titles, card titles |
| `text-body` | 16 / 24 | 400 | Body |
| `text-small` | 14 / 20 | 400 | Helper text, metadata |
| `text-caption` | 12 / 16 | 500 | Chips, labels |

### 11.2 Colour tokens

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--color-bg` | `#F8FAFC` | `#0B1220` | Page |
| `--color-surface` | `#FFFFFF` | `#111A2E` | Cards |
| `--color-border` | `#E2E8F0` | `#1F2A44` | Borders, dividers |
| `--color-text` | `#0F172A` | `#E2E8F0` | Main text |
| `--color-text-muted` | `#475569` | `#94A3B8` | Secondary text |
| `--color-primary` | `#4F46E5` | `#818CF8` | Primary actions, links |
| `--color-on-primary` | `#FFFFFF` | `#0B1220` | Text on primary |
| `--color-ok` | `#15803D` | `#4ADE80` | OK status text and icons |
| `--color-ok-bg` | `#DCFCE7` | `#0F2E1C` | OK chip background |
| `--color-edge` | `#B45309` | `#FBBF24` | EDGE status |
| `--color-edge-bg` | `#FEF3C7` | `#33260A` | EDGE chip background |
| `--color-below` | `#B91C1C` | `#F87171` | BELOW status, errors |
| `--color-below-bg` | `#FEE2E2` | `#3A1414` | BELOW chip background |
| `--color-focus` | `#4F46E5` | `#A5B4FC` | Focus ring |

Theme follows the system setting, with a manual override in Settings stored in `localStorage` (a convenience only).

### 11.3 Spacing, shape, elevation

- Spacing scale (4 px base): 4, 8, 12, 16, 24, 32, 48. Page padding 16 px on mobile, 24 px on desktop.
- Radius: 8 px for inputs and buttons, 12 px for cards, full for chips.
- Elevation: cards use a 1 px border, no shadows; dialogs use one soft shadow.
- Icons: one outline icon set (Lucide, via `lucide-react`), 20 px, always next to text.

### 11.4 Responsive behaviour

| Width | Layout |
| --- | --- |
| < 480 px | Single column; Plan table becomes stacked cards |
| 480–767 px | Single column; wider cards |
| ≥ 768 px | Top nav; subject cards in a 2-column grid |
| ≥ 1024 px | Content max 960 px; subject detail uses two columns (numbers left, upcoming/history right) |
