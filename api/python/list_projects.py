"""Lists the projects your token can see and the top level of each one.

LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with projects.read and content.read
"""
import os

from luxdrive import create_client
from luxdrive.api.nodes import get_node_children
from luxdrive.api.projects import get_project_root, list_accessible_projects
from luxdrive.models import ApiProblem


def check(result):
    # sync() returns the success model or an ApiProblem for a documented error status.
    if isinstance(result, ApiProblem):
        raise RuntimeError(f"{result.status} {result.code}: {result.detail} (trace {result.trace_id})")
    return result


client = create_client(os.environ["LUXDRIVE_URL"], token=os.environ["LUXDRIVE_TOKEN"])

for project in check(list_accessible_projects.sync(client=client)):
    print(f"\n{project.name}")
    root = check(get_project_root.sync(project.project_id, client=client))
    for child in check(get_node_children.sync(root.root_node_id, client=client)):
        kind = "file  " if child.document_id else "folder"
        print(f"  {kind} {child.name}")
