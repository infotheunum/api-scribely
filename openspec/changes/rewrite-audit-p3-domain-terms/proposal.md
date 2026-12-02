# Proposal: rewrite audit P3 — domain terms + coverage

## Why

Редакционный разбор (02.12.2026, Ethereum/PQAI): рерайтер инвертирует
`Post-quantum` / `Post-AI` в «будущее без ИИ и квантовых», упрощает
hash-based signatures, теряет пункты roadmap, оставляет `breakthroughs` и
связку «В завершение». P0–P2 это не закрыли.

## What Changes

- Prompt appendix V32 в коде → DRAFT notes **v41** (поверх ACTIVE v40):
  PQ/PAI, hash-sigs, ML-KEM≠ML-DSA, proposed≠approved, roadmap coverage,
  запрет связок, `##` при ≥3 блоках.
- Advisory filter `domain_terms` (critical на инверсию PQ/PAI).
- Banned defaults: `breakthroughs`, `В завершение`, `В заключение`.
- RU copy cleanup post-process (`ИИ моделей`, склеенные ФИО).
- Editorial near-dup default threshold 0.92 → 0.88.

## Non-goals

- Автоактивация промпта на prod (только DRAFT через `create_v32_from_active`).
- Hard-fail quality_gate / отдельный LLM crypto-audit stage.
- Полный fact-card pipeline для всех roadmap-пунктов.
