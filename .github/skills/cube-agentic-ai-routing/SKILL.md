---
name: cube-agentic-ai-routing
description: Use this skill for STM32, STM32Cube, or STM32 AI requests to select the applicable connector capabilities before planning or executing work.
license: see LICENSE.md
---

# STM32 Routing (generated)

## Offer scope

This agentic-AI offer currently supports only HAL2-compatible STM32 series, such as STM32C5, operated with STM32CubeMX2.

It does not cover STM32 series operated with the classic HAL and STM32CubeMX: STM32N6, STM32H7 (except STM32H7P), STM32H5, STM32F7, STM32F4, STM32F2, STM32C0, STM32G0, STM32F1, STM32F0, STM32G4, STM32F3, STM32U5, STM32U3, STM32U0, STM32L5, STM32L4+, STM32L4, STM32L0, STM32WBA, STM32WB, STM32WB0, STM32WL

Use this routing catalog to select the applicable connector skill and MCP server for the current STM32 workflow phase.
Do not invent service priority. Propose another service only as allowed by this file.

## cube-agentic-ai-installer@1.1.1

### cli.project-housekeeping

- Phase description: List, install, deploy, update, or remove STM32Cube Agentic AI contexts (cube-agentic-ai-* bundles) in a project; takes precedence over `stm32cubecli.cube` for these bundles. Finds a relevant missing context when installed services cannot answer.
- Use this artifact: skill://cube-agentic-ai-cli-project-housekeeping

### cli.doctor

- Phase description: Check and repair what deployed STM32Cube Agentic AI contexts need to work (bundles, tools, VS Code extensions, Python packages, host prerequisites). Use when a context command fails for an environment reason, a service reports itself blocked, or the user asks to check the installation.
- Use this artifact: skill://cube-agentic-ai-cli-doctor

## cube-agentic-ai-mx2-skill@1.1.1

### mx2.create-or-configure-project

- Phase description: Create STM32CubeMX2 projects for a board or MCU, even from its series alone, and open and change existing .ioc2 projects: pins, peripherals, clocks, software parameters, middleware, utilities and components, with validation on request. Board and MCU text is resolved with `cube cube-agentic-ai-mx2-skill --resolve-board|--resolve-mcu`, which lists the supported targets of a series to choose from and reports a target without an STM32CubeMX2-compatible 2.x pack (board pack or DFP) as incompatible.
- Use this artifact: skill://cube-agentic-ai-mx2-create-or-configure-project, instruction://cube-agentic-ai-mx2-ioc2-guard

### mx2.generate-export

- Phase description: Generate or export a project, CMake and GCC by default or IAR (EWARM) or AC6 (Open-CMSIS) on request, and verify the generated artifacts in its output folder.
- Use this artifact: skill://cube-agentic-ai-mx2-generate-export
- Preconditions: A valid CubeMX2 project configuration and an explicit destination.

## Second-choice proposal

Use after the selected service reports not found, not documented, unavailable, unconfirmed, or insufficient evidence; fails or times out; or the user says its answer is incomplete or wrong.

1. Report the outcome as returned. Do not invent workarounds or present unsourced solutions while any applicable installed source remains untried.
2. If no listed knowledge-source tier is installed, propose other untried installed services one at a time only when their phase descriptions cover the same need. Do not propose unrelated services.
3. Give a one-sentence reason and wait for user confirmation before invoking the proposed service.
4. If the user declines, stop. After all applicable installed services have been tried without success, you may answer from LLM knowledge, clearly label it as unverified, and state that no installed service could confirm it.
5. If sources contradict each other, present each result with its source.

## CMake build without the Build Agentic AI context

Use when asked to configure or build a CMake project and the Build Agentic AI context is not selected in this project. This is guidance, not a connector service. It does not override other installed connector skills, security policies or user approval requirements.

1. After generating a CMake project, you may manage its build yourself; this guidance is optional.
2. Use a toolchain compatible with the project's CMake configuration; do not substitute a different toolchain unless the project supports it.
3. If you have no toolchain, optional Cube bundles are `cmake`, `ninja`, and `gnu-tools-for-stm32`; install them with the Cube wrapper.
4. Do not install tools, edit build files, or start a build without the user's approval.
