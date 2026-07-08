# Category configs

Each category config should contain:

- category identity
- version
- aliases
- classification description
- contract description
- major terms
- classification keywords
- review-enabled flag
- grouped standard risk points
- review focus for each risk point

These files are source-of-truth assets for routing and review.

Current rollout rule:

- all configured categories should be available to the classifier
- only categories with `review_enabled: true` enter category-specific review
- newly added categories can start with `review_enabled: false` and empty `risk_groups`
- once the classification is stable, category-specific prompts/skills can be added incrementally
