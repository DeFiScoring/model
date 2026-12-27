# Claude Code

Follow [AGENTS.md](AGENTS.md). It holds the rules, commands and conventions for this repository.

The language migration is mandatory for new implementation. Read [the ADR](docs/architecture/language-migration.md), [the migration register](migration/README.md) and [#107](https://github.com/DeFiScoring/model/issues/107). Coordinate shared manifests and avoid adding any JavaScript.

Prioritize Python and Rust for the actual specialized models. Read [the portfolio ADR](docs/architecture/specialist-model-portfolio.md) and [#209](https://github.com/DeFiScoring/model/issues/209). Go and TypeScript are supporting interfaces only. Keep all existing qualification and safety gates.

@AGENTS.md
