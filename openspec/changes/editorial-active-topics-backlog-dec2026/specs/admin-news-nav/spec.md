# admin-news-nav (delta)

> Реализуется в репозитории `admin.theunum.io` (координационный spec).

## ADDED Requirements

### Requirement: News sidebar order matches editorial priority
In the Admin news navigation group, items MUST appear in this order:
1. Статьи  
2. Черновики AI  
3. Актуальная тема  
(other news items MAY follow unchanged).

#### Scenario: Sidebar render
- **WHEN** an editor opens Admin with `news.*` permissions
- **THEN** «Статьи» appears above «Черновики AI»
- **AND** «Черновики AI» appears above «Актуальная тема»
