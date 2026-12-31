# Agent IFC

Information flow control for Python agent workflows. A decision covers the exact
audience and the data and control dependencies of one proposed effect.

This repository contains experimental software for a trusted orchestrator.
It cannot sandbox arbitrary Python code or mediate unregistered network access.

## Check the policy core

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

See the [design notes](Agent-IFC-Architecture.md) for the threat model and the
[standalone simulator](ifc_lab.py) for the original paired examples.
