# Veritas-Eng: Constraint-Verified, MCP-Aware Engineering Agent Harness

Four-stage autonomous physical-engineering agent harness for Google's Physical-Engineering's Last Exam (PLE):
1. Deterministic pre-flight workspace, solver, and Streamable-HTTP MCP discovery (`taskbridge.MCPClient`).
2. Constraint-first engineering planner extracting exact deliverable paths, hard constraints, units, and governing codes.
3. Quantitative Python-verified solver loop (`numpy`, `scipy`, `sympy`, `pint`, `ezdxf`).
4. Fresh-context adversarial verifier guarding against hard-constraint violations (`0.4` score cap) and missing deliverables.
