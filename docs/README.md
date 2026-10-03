# Documentation

Read in this order. Together they define what to build, how, and in what order.

| Doc | What it answers |
| --- | --- |
| [PRD.md](PRD.md) | What we're building, for whom, and what success looks like |
| [SRS.md](SRS.md) | Exact, testable requirements, business rules and formulas |
| [ARCHITECTURE.md](ARCHITECTURE.md) | How the system is built: stack, components, data model, flows, deployment |
| [UI-UX.md](UI-UX.md) | Screens, bot messages, states, components, design tokens |
| [DEVELOPMENT-PLAN.md](DEVELOPMENT-PLAN.md) | Ordered tasks, dependencies, milestones, Definition of Done |
| [DECISIONS.md](DECISIONS.md) | Every decision made, and the ones still open |
| [ERP-CONTRACT.md](ERP-CONTRACT.md) | The ERP endpoints and fields we depend on |

## Rules

- These docs are the source of truth. If code disagrees with them, fix one of them in the same PR.
- Requirement IDs (`AUTH-06`, `BR-05`, …) are referenced from code tests, PRs and the plan. Never renumber; deprecate instead.
- Open decisions in DECISIONS.md block the tasks listed next to them.
