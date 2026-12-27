---
status: accepted
date: 2026-11-20
decision-makers: project owner
---

# Record decisions as MADR files in docs/decisions

## Context and Problem Statement

phonepad is meant to grow (see the ideas in `docs/STATE.md`). Anyone
working on it later needs to know why it is built the way it is.

## Decision Outcome

Chosen option: one [MADR 4.0.0](https://adr.github.io/madr/) file per decision, indexed in
`README.md`. Requirements live in `docs/SPEC.md`, changes per release in `CHANGELOG.md`.
