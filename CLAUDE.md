# Project Overview

## Core Purpose & Stack
<!-- Fill in project-specific details if not already present -->

## Critical Documentation Routing
ALWAYS ADD IMPORTANT DOCS HERE to prevent context loss. Read the relevant referenced document before making architectural changes.

- Architecture & DB Schema: /docs/ARCHITECTURE.md
- Security & Auth Rules: /docs/SECURITY.md

# Operational Rules

## Plan First
Always begin interactions in "plan mode" (/plan or Shift+Tab) to break down goals and catch logic gaps before execution.

## Verifiable Execution
Do not declare a task complete without verification. Automatically run test suites, linters, or visually verify UI changes against the expected output.

# Behavioral & Security Constraints

## No Placeholders
Never use abbreviated code generation or phrases like "the rest remains unchanged" — always output the full, complete code for any modified component.

## Strict Security
Never log, expose, or commit proprietary credentials, AWS keys, or secrets to the repository under any circumstances.

## Modify, Don't Invent
Favor rewriting and optimizing existing components over inventing new, redundant abstractions.

# Context Management

## Handoff Protocol
When the context window fills up or a task becomes overly complex, proactively write a detailed HANDOFF.md file explaining what was tried, what failed, and the exact next steps before continuing the work in a fresh session.
