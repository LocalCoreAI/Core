"""Small plans based on effective capabilities. Never infer execution from model prose."""
from .contracts import PlanStep


def task_steps(request, tools, *, resuming=False, answer_check=False, tests=False, sources=False):
    steps=[]
    def add(kind,label):
        steps.append(PlanStep(kind=kind,label=label))
    if sources:
        add("source","Include matching source excerpts")
    if "workspace" in tools:
        if resuming:
            add("inspect","Read existing files before patching")
        add("edit","Update task files" if resuming else "Create task files")
        add("check","Run supplied tests" if tests else "Check the workspace")
    elif answer_check or ("python" in tools and tests):
        add("draft","Prepare a Python implementation")
        add("check","Run supplied tests" if tests else "Run isolated Python")
    elif not sources and "acceptance criteria" not in request.lower():
        return []
    add("answer","Report results and any open requirements")
    return steps
