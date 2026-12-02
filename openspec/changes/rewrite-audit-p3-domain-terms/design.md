## Decisions

1. **domain_terms** — отдельный advisory filter рядом с glossary; инверсия
   PQ/PAI = `severity: critical`, упрощение hash-sigs = warning.
2. **Prompt V32 (код) / v41 (notes UI)** — appendix на ACTIVE v40;
   `create_v32_from_active` → DRAFT only; активация вручную после merge.
3. **Banned** — code defaults ∪ AppSetting; `breakthroughs` /
   «В завершение» как `bad_translation` / `evaluation` (warning).
4. **RU cleanup** — deterministic в schema validator после money typography;
   склеенные ФИО: lowercase+Uppercase Cyrillic insert space.
5. **Near-dup** — только default в коде `0.88`; уже записанный AppSetting
   на prod правится вручную в admin.
