# Common UMS Product Requirements

## Objective

Evolve this repository into a customer-independent utility management backend.
Onboard Tarashima Apparel (Bitopi Group), Debonair Group, and future customers by
configuration, licensing, reusable templates, and administration rather than
customer-specific source changes.

## Supported deployment and product

Support on-premises, cloud SaaS, and hybrid installations. Retain a modular
Django monolith with PostgreSQL/TimescaleDB and Redis. Backend capabilities
include identity, tenants and location hierarchy, hierarchical authorization,
module/feature registry, local license verification, navigation, utility and
asset configuration, protocols and metrics, edge contracts, telemetry, analytics,
ESG, alerts, notifications, maintenance, reporting, audit, and administration.

## Configuration principles

Customer names, labels, optional hierarchy levels, utilities, equipment,
navigation, dashboards, roles, and assignments are tenant configuration, not
hardcoded branches. Platform-owned stable codes identify supported capabilities.
Configuration is declarative and cannot execute arbitrary Python, SQL, or JS.
Tarashima and Debonair examples are templates, not universal seeded records.

## Boundaries and safety

The vendor licensing authority, standalone edge runtime, and frontend are
separate deliverables. This repository implements the license client and backend
contracts only. Monitoring remains read-only absent separately approved control
features. License-server outages must not create uncontrolled monitoring
interruption. Grace/expiry policy requires owner decision; offline clients cannot
receive immediate revocation. Client-hosted software is not completely
tamper-proof.

## Acceptance

Models or placeholder APIs alone do not complete a capability. Require tested
behavior, authorization, reviewed migrations, documented contracts, and relevant
qualification. Workload figures are targets until benchmarked.
