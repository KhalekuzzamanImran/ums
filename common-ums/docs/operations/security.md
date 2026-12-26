# Security operations

Use least privilege. Django superusers are platform operators; tenant administrators use organization roles. Rotate credential encryption keys and device credentials using controlled services. Revoke JWT refresh tokens on logout/incident response. Review audit events for authentication, permission, credential, configuration, alert and report actions. Never export plaintext device secrets to logs, queue payloads, reports, or monitoring systems.
