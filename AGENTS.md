# Fantasy D3 Baseball/Softball

## Product

- Django templates and local CSS/JavaScript. Keep the navy navigation, compact tables, plain labels, and accessible forms.
- Shared baseball/softball catalog and statistics live in `league`. Accounts and private fantasy competitions live in `competition`.
- Every fantasy object and query must have an explicit league boundary. Use Django authentication and CSRF protection.
- Real players may be rostered once in each fantasy league. Player availability, scoring, and drafts are league specific.
- Conferences and roster membership are season aware. Never infer a conference from a fantasy league.
- Preserve historical lineup and ownership records when players move. Use Decimal for points and integer outs for pitching.
- External ingestion must validate a complete payload before committing. Never silently substitute malformed statistics with zero.

## Development

```text
uv sync
uv run python manage.py migrate
uv run python manage.py test --settings=fantasy_baseball.test_settings
uv run python manage.py runserver
```

- Read README.md for configuration and command usage.
- Use `skills/catalog-maintenance/SKILL.md` for repeatable roster, conference, image, and statistics maintenance. Only the meta commissioner may change shared source facts.
- Demo leagues and sample conferences are isolated and read-only. Never use real league data in public demos.
- Add regression tests for authorization, ingestion, scoring, roster transactions, and drafting changes.
- Do not connect to or deploy to PythonAnywhere during development.
- Deployment and CI are deferred. Run checks locally; keep hosted workflows manual-only and do not dispatch them.
- Do not commit secrets, databases, local snapshots, or downloaded browser state.
- Commit subjects need a body with 1–4 `-` bullets describing the change.
- Keep CLAUDE.md as the single line `@AGENTS.md`.
