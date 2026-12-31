# Version 1.0 gateway quotations

The version 1.0 response parser keeps exact quotes, source identity and spans. It
replaces the provider's proposed conclusion with the fixed label “Source excerpts”.
An exact match establishes where the quoted characters occur. It supplies no judgment
about the implication, unit, assumption, scope or completeness of an excerpt.

The response schema and malformed-quote error codes are unchanged. The existing
live-rights gate still checks the exact evidence before it renders excerpts. The
receipt hashes the returned label and individual quote pins with support marked
`not_checked`. The typed response and replay work from #271 and #329 can apply its
own separately verified conclusions when that stack reaches the gateway.
