"""Support types available to candidate code inside the sandbox.

Candidates for linked-list and tree tasks import these with
``from aicb_support import ListNode, TreeNode``.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Optional

MAX_LINKED_NODES = 1_000_000


class ListNode:
    __slots__ = ("val", "next")

    def __init__(self, val: Any = 0, next: Optional["ListNode"] = None) -> None:  # noqa: A002
        self.val = val
        self.next = next

    def __repr__(self) -> str:
        return f"ListNode({self.val!r})"


class TreeNode:
    __slots__ = ("val", "left", "right")

    def __init__(
        self, val: Any = 0, left: Optional["TreeNode"] = None, right: Optional["TreeNode"] = None
    ) -> None:
        self.val = val
        self.left = left
        self.right = right

    def __repr__(self) -> str:
        return f"TreeNode({self.val!r})"


def list_to_linked(values: list[Any]) -> Optional[ListNode]:
    head: Optional[ListNode] = None
    for value in reversed(values):
        head = ListNode(value, head)
    return head


def linked_to_list(head: Any) -> Any:
    out = []
    seen = set()
    node = head
    while node is not None:
        if id(node) in seen:
            return {"__error__": "CycleInResult", "prefix": out[:20]}
        seen.add(id(node))
        out.append(node.val)
        if len(out) > MAX_LINKED_NODES:
            return {"__error__": "ResultTooLong"}
        node = node.next
    return out


def list_to_tree(values: list[Any]) -> Optional[TreeNode]:
    if not values or values[0] is None:
        return None
    root = TreeNode(values[0])
    queue = deque([root])
    i = 1
    while queue and i < len(values):
        node = queue.popleft()
        if i < len(values) and values[i] is not None:
            node.left = TreeNode(values[i])
            queue.append(node.left)
        i += 1
        if i < len(values) and values[i] is not None:
            node.right = TreeNode(values[i])
            queue.append(node.right)
        i += 1
    return root


def tree_to_list(root: Any) -> list[Any]:
    out: list[Any] = []
    queue = deque([root])
    while queue:
        node = queue.popleft()
        if node is None:
            out.append(None)
            continue
        out.append(node.val)
        queue.append(node.left)
        queue.append(node.right)
        if len(out) > MAX_LINKED_NODES:
            break
    while out and out[-1] is None:
        out.pop()
    return out
