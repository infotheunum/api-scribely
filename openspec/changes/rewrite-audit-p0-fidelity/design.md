## Context

Аудит F01–F09 / S01: достоверность важнее объёма. В коде уже есть
`fact_diff` + `run_rewrite_review`, но orchestrator dead-letter'ит только при
`quality_gate.enabled=true`. Semantic LLM (filter 6) дорогой — для P0
достаточно детерминированных critical из filters 1–5.

## Decisions

1. **New AppSetting `quality_gate.critical_facts_block` (default true)**  
   Когда true и `critical_count > 0` после filters 1–5 → ValueError → regenerate
   (существующий retry path). Semantic LLM по-прежнему только при
   `quality_gate.enabled`.

2. **Sparse source profile**  
   `source_chars < 800` → hard_min 900, target 900–1400. Не требовать 2500 на
   заголовке+excerpt.

3. **Incomplete markers**  
   Эвристика по тексту источников + короткий объём →
   `review_report["source_incomplete"]=true`; длина как sparse.

4. **Prompt v29 DRAFT**  
   Append к active через `create_v29_from_active`; не мутировать ACTIVE при чтении.

## Risks

- Рост failed dispatch / deferred queue на слабых моделях. Смягчение: regenerate
  3 попытки уже есть; мониторить `rewrite_validation_failed`.
- False-positive fact_diff → лишние retry. Опираемся на текущие тесты filters.
