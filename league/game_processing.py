"""Shared strict source preparation with bounded official-school recovery."""
from itertools import islice

from league.ingestion import TeamIdentityConflict
from league.published_totals import TotalsAuditError
from league.sources import SourceError, canonical_url, require_source_host, school_source_hosts


def prepare_source_game(game, options, *, imported_teams, reader, preparer, recoveries,
                        trace=None, phase=None, content_sink=None, published_validator=None):
    """Read one primary and at most two verified school alternatives, without writes.

    Every attempt must independently pass date/opponent/score checks and normal
    roster identity resolution. No names, statistics, or fixture facts are merged.
    """
    trace = trace if trace is not None else {}

    def mark(value):
        trace['phase'] = value
        if phase:
            phase(value)
        if value == 'calendar_scores':
            trace['parsed'] = True

    def attempt(context, source_options):
        trace.update(parsed=False, calendar_scores_validated=False, independent_totals_validated=False,
                     identity_validated=False)
        bodies = []

        def capture(body):
            bodies.append(body)
            if content_sink:
                content_sink(body)

        mark('source_identity')
        parsed = reader(context, source_options, phase=mark, content_sink=capture)
        trace.update(parsed=True, calendar_scores_validated=True, published_totals=parsed.get('totals', {}),
            parsed_rows={kind: sum(len(rows) for rows in parsed.get(kind, {}).values()) for kind in ('hitting', 'pitching')})
        trace['extra_stat_warnings'] = parsed.get('extra_stat_warnings', [])
        if published_validator:
            mark('independent_totals')
            if not bodies:
                raise SourceError('Independent total validation requires the captured source body.')
            trace['independent_published_totals'] = published_validator(bodies[-1], parsed)
            trace['independent_totals_validated'] = True
        mark('roster_identity')
        prepared = preparer(parsed, game_date=context['date'], sport=source_options['sport'], imported_teams=imported_teams,
            team_sources={context[side + '_team_name']: context.get(side + '_source') or {} for side in ('away', 'home')})
        trace['identity_validated'] = True
        return context, parsed, prepared

    try:
        return attempt(game, options)
    except TeamIdentityConflict:
        raise
    except SourceError as primary_error:
        if options.get('no_recovery'):
            raise
        trace.update(original_url=game.get('box_score_url', ''), original_error=str(primary_error),
                     original_phase=trace.get('phase'))
        last_error = primary_error
        seen = {canonical_url(game['box_score_url'])} if game.get('box_score_url') else set()
        mark('recovery')
        for recovery in islice(recoveries(game, capture_dir=options.get('capture_dir'),
                                         refresh=options.get('refresh', False), maximum=2), 2):
            url = canonical_url(recovery['box_score_url'])
            if url in seen:
                continue
            seen.add(url)
            hosts = recovery.get('expected_hosts') or set().union(*(
                school_source_hosts(item['schedule_url']) for item in recovery.get('provenance', []) if item.get('schedule_url')))
            attempt_trace = {'url': url, 'provenance': recovery.get('provenance', [])}
            trace.setdefault('recovery_attempts', []).append(attempt_trace)
            trace.update(recovered_url=url, recovery=recovery.get('provenance', []))
            try:
                if not hosts or not recovery.get('provenance'):
                    raise SourceError('Recovery requires an official school schedule authorization.')
                require_source_host(url, hosts)
                result = attempt({**game, 'box_score_url': url}, {**options, 'expected_hosts': hosts})
            except TeamIdentityConflict:
                raise
            except (SourceError, TotalsAuditError) as exc:
                attempt_trace.update(error=str(exc), error_class=type(exc).__name__, phase=trace.get('phase'))
                last_error = exc
            else:
                attempt_trace['status'] = 'ok'
                return result
        raise last_error
