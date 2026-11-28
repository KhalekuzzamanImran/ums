# GitLab deployment model

Use protected `main`/`develop` branches, merge requests, immutable container tags based on commit SHA, a single migration job per deployment, staging smoke tests, and manual approval for production. Do not run migrations independently in every application replica. Use expand/migrate/contract for risky schema changes.
