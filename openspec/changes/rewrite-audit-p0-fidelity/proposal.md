## Why

Редакционный аудит 1–2 декабря 2026 (`docs/Аудит_Качества_Рерайта_Дек2026.md`)
показал: рерайтер теряет факты, выдумывает даты/утверждения и добивает объём
водой. Критические расхождения `fact_diff` сейчас только advisory
(`quality_gate.enabled=false`), поэтому недостоверные черновики уходят в Export.

## What Changes

- Включить блокировку по critical findings фильтров 1–5 по умолчанию
  (`quality_gate.critical_facts_block`), без обязательного платного semantic LLM.
- Для truncated/sparse источников снизить hard-min и target объёма, чтобы не
  провоцировать фантазии ради `BODY_MIN=1500`.
- Детект неполного источника (excerpt / read more / короткий текст) → флаг в
  review_report и sparse-профиль длины.
- Append-only prompt **v29** (DRAFT): hedges, запрет ложной каузации, запрет
  безличных «экспертов», связка «число + определение показателя».

## Non-goals

- Полный multi-step fact-card LLM pipeline (P1+).
- Смысловые дубли до dispatch (P1).
- Автоактивация v29 в prod (только DRAFT-кандидат; активация — админ).
- Правки бэка Unum.

## Impact

- Больше regenerate / dead-letter на кластерах с выдуманными датами и цифрами.
- Короче честные черновики по RSS-фрагментам.
- Редакторы видят `source_incomplete` в review_report.
