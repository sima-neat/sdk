"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Dependency-graph graphviz export, from pasha's SiMa.ai module
``pasha/modules/simaai/graph.py``.
"""

from __future__ import annotations

import graphviz
from pathlib import Path

def make_unique_nodes(graph: dict[str, list[str]]) -> set[str]:
    nodes = set()

    for k, l in graph.items():
        nodes.add(k)
        for v in l:
            nodes.add(v)

    return nodes


def make_alias_nodes(unique_nodes: set[str]) -> dict[str, str]:
    return {v: f"A{i}" for i, v in enumerate(unique_nodes)}


def make_color_nodes(unique_nodes: set[str]) -> dict[str, str]:
    return {v: f"{hash(v):06x}" for v in unique_nodes}


def make_graphviz_sima(
    graph: dict[str, list[str]],
    alias_nodes: dict[str, str],
    alias_colors: dict[str, str],
    sima_packages: set[str],
    path: Path,
):
    dot = graphviz.Digraph(comment="Sima Deps", node_attr={"style": "filled"})

    with dot.subgraph(name="cluster_0") as s_sima:

        s_sima.attr(label="sima packages")

        for k, v in alias_nodes.items():
            if k in sima_packages:
                s_sima.node(v, k, color=f"#{alias_colors[k]}")

    for k, l in graph.items():

        for v in l:
            if k in sima_packages and v in sima_packages:
                dot.edge(alias_nodes[k], alias_nodes[v], color=f"#{alias_colors[k]}")

    dot.render(f"{path}/sima-deps.gv")


def make_graphviz_all(
    graph: dict[str, list[str]],
    alias_nodes: dict[str, str],
    alias_colors: dict[str, str],
    sima_packages: set[str],
    path: Path,
):
    dot = graphviz.Digraph(comment="All Deps", node_attr={"style": "filled"})

    with dot.subgraph(name="cluster_0") as s_sima:

        s_sima.attr(label="sima packages")

        for k, v in alias_nodes.items():
            subgraph = s_sima if k in sima_packages else dot

            subgraph.node(v, k, color=f"#{alias_colors[k]}")

    for k, l in graph.items():
        for v in l:
            dot.edge(alias_nodes[k], alias_nodes[v], color=f"#{alias_colors[k]}")

    dot.render(f"{path}/all-deps.gv")


def export_graphviz_deps(graph: dict[str, list[str]], path: Path) -> None:
    nodes = make_unique_nodes(graph)

    sima_packages_by_keys = set(graph.keys())
    sima_packages_by_name = set([k for k in nodes if "sima" in k])
    sima_packages = sima_packages_by_keys.union(sima_packages_by_name)

    alias_nodes = make_alias_nodes(nodes)
    alias_colors = make_color_nodes(nodes)

    make_graphviz_sima(graph, alias_nodes, alias_colors, sima_packages, path)
    make_graphviz_all(graph, alias_nodes, alias_colors, sima_packages, path)
