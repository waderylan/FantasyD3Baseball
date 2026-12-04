# Fantasy D3 Baseball

## Product

- Django and server-rendered Bootstrap. Keep the navy sidebar, compact tables, plain labels, and accessible forms.
- Shared real baseball catalog and statistics live in `league`. User accounts and private fantasy competitions live in `competition`.
- Every fantasy object and query must have an explicit league boundary. Use Django authentication and CSRF protection.
- Real players may be rostered once in each fantasy league. Player availability, scoring, and drafts are league specific.
- Conferences and roster membership are season aware. Never infer a conference from a fantasy league.
- Preserve historical lineup and ownership records when players move. Use Decimal for points and integer outs for pitching.
- External ingestion must validate a complete payload before committing. Never silently substitute malformed statistics with zero.

## Development

```text
uv sync
uv run python manage.py migrate
uv run python manage.py test
uv run python manage.py runserver
```

- Read README.md for configuration and command usage.
- Add regression tests for authorization, ingestion, scoring, roster transactions, and drafting changes.
- Do not connect to or deploy to PythonAnywhere during development.
- Do not commit secrets, databases, local snapshots, or downloaded browser state.
- Commit subjects need a body with 1–4 `-` bullets describing the change.
- Keep CLAUDE.md as the single line `@AGENTS.md`.
