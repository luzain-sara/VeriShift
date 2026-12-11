# VeriShift

### Modernize the code. Preserve the behaviour.

**Verified AI Modernization of Legacy Code**

CODERED'26 | Niveus Solutions | Track 01 | PS 01

## Overview

VeriShift is a Gemini-powered modernization assurance platform designed to detect hidden behavioural changes during COBOL-to-Python migration.

Unlike conventional AI-based code translation tools, VeriShift challenges the adequacy of existing tests through business-rule-aware semantic mutation testing and verification-gap-driven test generation.

## The Problem

AI-generated modernized code can pass existing tests while silently altering critical business rules, financial calculations, boundary conditions and error-handling behaviour.

The real risk isn't failed translation. It's undetected behavioural change.

## Core Capabilities

- **Understand & Translate:** Gemini-assisted legacy code analysis, source-linked business-rule extraction and COBOL-to-Python translation.
- **Execute & Verify:** Isolated execution of both implementations using identical inputs and deterministic output comparison.
- **Challenge & Improve:** Semantic mutation testing, surviving mutation analysis and targeted test generation.
- **Review & Approve:** Source-linked evidence, unresolved-risk reporting and human approval.

## Technical Innovations

1. Executable business-rule contracts.
2. Business-rule-aware semantic mutation testing.
3. Verification-gap-driven test generation.
4. Evidence-driven review prioritization.

## Technology Stack

| Layer | Technologies |
|---|---|
| AI Intelligence | Google Gemini API |
| Frontend | React, TypeScript, Monaco Editor |
| Backend | Python, FastAPI, Pydantic |
| Execution | GnuCOBOL, Docker, Python |
| Verification | Python AST, Pytest |
| Evidence & Reporting | SQLite, JSON, HTML |
| Version Control | Git, GitHub |

## Team Nova

| Member | Technical Ownership |
|---|---|
| Luzain Sara Mansoor — Team Lead | AI Intelligence, Core Verification & Mutation Engine |
| Rachana Shende | Product Workspace, Backend API & Execution Infrastructure |
| Vaishnavi H | Legacy Systems, Test Engineering & Experimental Evaluation |

## Development Status

Shortlisted for Round 2 of CODERED'26.

The prototype is currently under development.

## Engineering Principles

- Original COBOL serves as the behavioural reference.
- Gemini assists with reasoning and generation.
- Deterministic execution provides verification evidence.
- Passing tests do not prove complete behavioural equivalence.
- Human engineers retain final approval authority.

---

**VeriShift — Verify the code. Challenge the tests.**
