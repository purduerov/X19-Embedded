---
name: cube-agentic-ai-mx2-ioc2-guard
description: Use when an STM32CubeMX2 .ioc2 file is in context.
applyTo: "**/*.ioc2"
---
# STM32CubeMX2 project files

Never edit, parse or read an `.ioc2` file directly. Change a project only through the `cube-agentic-ai-mx2-create-or-configure-project` skill, and generate it only through the `cube-agentic-ai-mx2-generate-export` skill.

Before an edit, check the read-only flag as rule 20 of that skill says: if set, advise a copy under another path or an unlock at the user's risk.
