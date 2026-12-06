# Design: source-quality-gates

## Approach

1. **Poller** — `_should_fetch_article(source, entry)` учитывает
   `looks_summary_only`, `len(summary) < min_body_chars`, `always_fetch`,
   `skip_rss_body`. Fetch через `fetch_article`; `withheld` → skip item.
2. **Rank** — `libs/common/source_quality.py`: sort key + `take_top_raw_items(n=3)`.
   Auto/theme `_build_source_refs` используют helper.
3. **Incomplete** — общие маркеры в `source_quality.source_text_looks_incomplete`;
   orchestrator реэкспортирует/использует тот же список. Auto dispatch
   quarantine до Enrich; theme materialize fail с явным reason.
4. **Config** — только JSON на `Source.config`, без миграции схемы.

## Risks

- Больше HTTP с poller (TIER_2/3) → rate-limit; смягчается порогом 1000 и
  skip длинных full RSS.
- Incomplete-маркеры могут ложно срабатывать на нормальный текст со словами
  «read more» в цитате — маркеры как сейчас, точечно расширяем.
