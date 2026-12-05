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
- Keep shared UI rules below when changing any page, including source administration and simulator controls.
- Do not connect to or deploy to PythonAnywhere during development.
- Deployment and CI are deferred. Run checks locally; keep hosted workflows manual-only and do not dispatch them.
- Do not commit secrets, databases, local snapshots, or downloaded browser state.
- Commit subjects need a body with 1–4 `-` bullets describing the change.
- Keep CLAUDE.md as the single line `@AGENTS.md`.

## UI

- Use one shared shell and top navigation. Public, account, catalog, league, and simulator pages inherit `competition/base.html`; `public_base.html` changes only the content container. Native Django administration keeps its forms and uses the same theme tokens.
- Define colors, typography, spacing, corner radii, control sizes, and focus colors once in `competition/static/competition/theme.css`. Page styles use those tokens and add layout only. Keep both light and dark themes readable.
- Keep the navy header, one blue action color, system sans-serif type, and tabular numeric statistics. Frame actual objects and forms; use space and plain dividers for ordinary sections.
- Use plain links for league, team, player, and conference identities, page navigation, and pagination. Main and section navigation use an underline for the current page. Reserve filled blue buttons for primary actions and quiet secondary buttons for form actions. Keep real anchor destinations and visible keyboard focus; do not box ordinary links.
- Design for a laptop window first. At phone widths, stack content and keep action targets at least 44px tall. Desktop controls are at least 40px tall. Tables retain readable columns and scroll inside a named, keyboard-accessible region.
- Keep player identity and essential results close to search. Put secondary filters and infrequent settings in labeled disclosures. Preserve selected filters and open sections containing validation errors.
- Keep league identity visible. Group secondary league tools instead of giving every action equal navigation weight. Current pages have `aria-current`; closed menus cannot receive focus, and Escape returns focus to their trigger.
- Use real player portraits and school logos with stable-size initials as fallbacks. Do not add stock imagery, decorative icons, gradients, status dots, pill buttons, greeting heroes, uppercase eyebrow labels, or rows of marketing cards.
- Use short, plain labels and explain empty states with a useful next action. Keep protocol names, internal IDs, and raw data in operator reports or necessary commissioner reference sections.
- Preserve routes, submitted field names, CSRF, permissions, feature flags, data boundaries, and demo isolation during UI work. The all-player catalog requires sign-in; fantasy ownership and scoring remain league specific.
- Verify desktop and phone widths, both themes, keyboard focus, visible form errors, and actual running screens. Passing template tests alone does not validate the layout. See `docs/UI.md` for the shared components and research references.
