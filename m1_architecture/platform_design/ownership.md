# Team-ownership map (Lab 1, step 1)

One row per container of the shared platform. Rules: every container has exactly **one** owner team; every team owns
at least one container and consumes at least two owned by other teams. Teams: T1 platform core, T2 knowledge,
T3 agents, T4 assurance and monitoring (`02_Capstone/Capstone_Brief.md`).

Column meanings:
- **Interface**: how others call it: REST (`/v1/...`), MCP tool, or A2A agent.
- **Data class**: public, internal or restricted.
- **Tenancy**: pooled (shared by all teams), bridge (shared service, separate data per team) or siloed (one per team).
- **SLO owner**: the team paged when it breaks.

The first row is a worked example; change it if your class decides differently.

| Container | Owner team | Consumers (teams) | Interface | Data class | Tenancy | SLO owner |
| --- | --- | --- | --- | --- | --- | --- |
| Model gateway (`/v1/chat`, routes, budgets) | T1 | T2, T3, T4 | REST, team key | internal (prompts may hold filing text) | pooled, per-team budgets | T1 |
| | | | | | | |
| | | | | | | |
| | | | | | | |
| | | | | | | |
| | | | | | | |
| | | | | | | |

**Check before 12:00**: does every team appear at least once as owner and at least twice in the consumers column of
rows it does not own?
