## 1. Data

- [x] 1.1 Enums + models: ActiveTopicSnapshot, ThemeRewriteJob, Draft.generation_mode/meta
- [x] 1.2 Alembic migration from origin/dev head
- [x] 1.3 AppSetting defaults for dispatch.mode and active-topics thresholds

## 2. Worker

- [x] 2.1 Gate `run_dispatch_cycle` when mode != auto; set generation_mode=auto on persist
- [x] 2.2 `active_topics` build + supersede + scheduler cron 08–20
- [x] 2.3 `theme_pipeline` queue → Enrich/Rewrite → Draft manual
- [x] 2.4 Theme tick gated on mode=manual

## 3. API / Export

- [x] 3.1 M2M dispatch-mode GET/PUT + cancel queued on switch to auto
- [x] 3.2 M2M active-topics GET + rebuild
- [x] 3.3 M2M theme-rewrite POST/GET/DELETE
- [x] 3.4 Export generation_mode + filter

## 4. Tests / docs / PR

- [x] 4.1 Tests for mutex, topics
- [x] 4.2 Update Export API doc + mark curated draft doc agreed
- [ ] 4.3 PR to dev
