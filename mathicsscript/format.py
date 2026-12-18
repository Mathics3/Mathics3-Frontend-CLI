"""
Format Mathics3 and display objects
"""

import importlib
import math
import queue
import random
import re
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from tempfile import NamedTemporaryFile
from typing import Final

import networkx as nx
from mathics.core.atoms import String
from mathics.core.evaluation import Evaluation
from mathics.core.expression import BoxError, Expression
from mathics.core.symbols import Symbol
from mathics.core.systemsymbols import (
    SymbolAborted,
    SymbolExportString,
    SymbolFailed,
    SymbolFullForm,
    SymbolGraphics,
    SymbolGraphics3D,
    SymbolImage,
    SymbolInterpretationBox,
    SymbolMathMLForm,
    SymbolOutputForm,
    SymbolPlot,
    SymbolStandardForm,
    SymbolTeXForm,
)
from mathics.eval.strings import eval_ToString
from mathics.format.box import format_element
from mathics.session import get_settings_value

PyMathicsGraph = Symbol("Pymathics`Graph")

drawing_available = {
    "matplotlib": find_spec("matplotlib") is not None,
    "cairosvg": find_spec("cairosvg") is not None,
}
matplotlib_version = "??"

if drawing_available["matplotlib"]:
    try:
        matplotlib_version = version("matplotlib")
    except PackageNotFoundError:
        pass

_asymptote_checked = False
_mp_image_checked = False
_pyplot_checked = False
_svg2png_checked = False

asymptote_graph = None
mp_image = None
plt = None
svg2png = None

node_size: int = 300  # this is networkx's default size


def draw_image(pyplot, args):
    """
    Draw a Pillow image using Matplotlib.
    This should be called only from the Main thread.
    """
    pillow_img, cmap = args
    ax = pyplot.axes([0.0, 0.0, 1.0, 1.0])
    ax.set_axis_off()
    ax.imshow(pillow_img, cmap=cmap)
    pyplot.show()


def draw_network_graph(pyplot, G):
    """
    Format and draw a Networkx Graph.
    This should be called only from the Main thread.
    """
    # FIXME handle graphviz as well

    global node_size
    global cached_pair

    cached_pair = None

    graph_layout = G.graph_layout if hasattr(G, "graph_layout") else None
    node_shape = G.node_shape if hasattr(G, "node_shape") else "o"

    node_size = DEFAULT_NODE_SIZE
    draw_options = {
        "node_size": node_size,
        "node_shape": node_shape,
        # "with_labels": vertex_labels # Set below
        # "font_size": 12,        # Harmonized
        # "node_color": "white",  # Set below
        # "edgecolors": "black",  # Set below
        # "width": 5,             # Marmonized
    }

    vertex_labels = G.vertex_labels if hasattr(G, "vertex_labels") else False
    if vertex_labels:
        draw_options["with_labels"] = bool(vertex_labels)

    if hasattr(G, "title") and G.title:
        _fig, ax = pyplot.subplots()  # Create a figure and an axes
        ax.set_title(G.title)

    layout_fn = None
    if graph_layout:
        if not isinstance(graph_layout, str):
            graph_layout = graph_layout.get_string_value()
        layout_fn = NETWORKX_LAYOUTS.get(graph_layout, None)
        if graph_layout in ["circular", "spiral", "spiral_equidistant"]:
            pyplot.axes().set_aspect("equal")

    harmonize_parameters(G, draw_options)

    if layout_fn:
        nx.draw(G, pos=layout_fn(G), **draw_options)
    else:
        nx.draw_shell(G, **draw_options)
    pyplot.show()


def draw_plot(pyplot, img):
    """
    Draw a graphics image (e.g. an SVG) using Matplotlib
    This should be called only from the Main thread.
    """
    ax = pyplot.axes([0.0, 0.0, 1.0, 1.0])
    ax.set_axis_off()
    ax.imshow(img)
    pyplot.show()


def draw_tex(pyplot, tex):
    """
    Draw AMSLaTeX text.
    This should be called only from the Main thread.
    """
    _, ax = pyplot.subplots(figsize=(3, 2))
    ax.axis("off")
    ax.text(
        0.5,
        0.5,
        rf"${tex}$",
        size=50,
        ha="center",
        va="center",
        transform=ax.transAxes,
    )
    pyplot.show()


# A place to put plots, graphs, TeX text and images. The MainThread will pick this up and show it.
drawing_queue: queue.Queue = queue.Queue()


def format_output(evaluation: Evaluation, expr, format=None):
    """
    Handle unformatted output using the *specific* capabilities of mathicsscript

    evaluation.py format_output() from which this was derived is similar but
    it can't make use of a front-ends specific capabilities.
    """

    def eval_boxed(result, fn: Callable, evaluation, **options):
        try:
            boxed = fn(evaluation=evaluation, **options)
        except BoxError:
            boxed = None
            if not hasattr(evaluation, "seen_box_error"):
                evaluation.seen_box_error = True
                evaluation.message(
                    "General",
                    "notboxes",
                    Expression(SymbolFullForm, result).evaluate(evaluation),
                )

        return boxed

    if format is None:
        format = evaluation.format

    if isinstance(format, dict):
        return {k: evaluation.format_output(expr, f) for k, f in format.items()}

    expr_type = expr.get_head_name()
    expr_head = expr.get_head()

    if expr_head is SymbolMathMLForm:
        format = "xml"
        elements = expr.elements
        if len(elements) == 1:
            expr = elements[0]
    elif expr_head is SymbolTeXForm:
        format = "tex"
        elements = expr.elements
        if len(elements) == 1:
            expr = elements[0]
        render_TeXForm = get_settings_value(
            evaluation.definitions, "Settings`$UseMatplotlib"
        ) and get_settings_value(evaluation.definitions, "Settings`$RenderTeXForm")

        if render_TeXForm and drawing_available["matplotlib"]:
            boxed = format_element(expr, evaluation, SymbolTeXForm)
            if hasattr(boxed, "head") and boxed.head is SymbolInterpretationBox:
                inner_box = boxed.elements[0]
                box_str_sans_quotes = inner_box.value[1:-1]

                drawing_queue.put((draw_tex, box_str_sans_quotes))
                return String(box_str_sans_quotes)

    elif expr_head is SymbolImage and get_settings_value(
        evaluation.definitions, "Settings`$UseMatplotlib"
    ):
        if get_mp_image():
            if hasattr(expr, "pil") and not hasattr(expr, "pillow"):
                expr.pillow = expr.pil()

            if hasattr(expr, "pillow"):
                cmap = "gray" if expr.color_space == "Grayscale" else None
                # Queue the Pillow image and colormap for display from the MainThread.
                drawing_queue.put((draw_image, (expr.pillow, cmap)))

    elif (
        expr_head in (SymbolGraphics, SymbolPlot)
        and get_settings_value(evaluation.definitions, "Settings`$UseMatplotlib")
        and (mp_image := get_mp_image())
        and (svg2png := get_svg2png())
    ):
        svg_expr = Expression(SymbolExportString, expr, String("SVG"))
        svg_str = svg_expr.evaluate(evaluation).to_python(string_quotes=False)
        try:
            with NamedTemporaryFile(
                mode="w+b", suffix=".png", prefix="mathicsscript-"
            ) as temp_png:
                svg2png(bytestring=svg_str, write_to=temp_png.name)
                img = mp_image.imread(temp_png)
        except Exception:  # noqa
            pass
        else:
            # Queue plot image data for display on MainThread.
            drawing_queue.put((draw_plot, img))
        return expr_type
    elif (
        expr_head in (SymbolGraphics, SymbolPlot, SymbolGraphics3D)
        and get_settings_value(evaluation.definitions, "Settings`$UseAsymptote")
        and get_asymptote()
    ):

        # Using TeXForm below is hoaky: in mathics core circa 10.x, it implies
        # Asymptote is going to be used for *rendering*.
        # This needs to be fixed in mathics-core, but that work will require
        # major changes.
        # We do basically the same work without the overhead that ExportString[expr, "ASY"] does
        # but may rethought and adjusting too.
        asy_expr = eval_ToString(expr, SymbolTeXForm, "UTF8", evaluation)
        try:
            asy_str = strip_asy_block(asy_expr.value)
        except ValueError:
            return expr_type

        else:
            from mathicsscript.asy2 import display_asy_file

            # We use outformat="svg" since the defaults "eps" and "pdf" require
            # more machinery and can therefore be more fragile.
            display_asy_file(asy_str, outformat="svg")

            # Older variant:
            # from mathicsscript.asymptote import write_asy_and_view
            # write_asy_and_view(asy_str)

        return expr_type

    if expr is SymbolAborted:
        evaluation.out = ["$Aborted"]
        evaluation.last_eval = SymbolAborted
        return "$Aborted"
    elif expr is SymbolFailed:
        evaluation.out = ["$Failed"]
        evaluation.last_eval = SymbolFailed
        return "$Failed"
    if format == "text":
        if isinstance(expr, String):
            return expr.value
        result = expr.format(evaluation, SymbolOutputForm)
    elif format == "xml":
        result = Expression(SymbolStandardForm, expr).format(
            evaluation, SymbolMathMLForm
        )
    elif format == "tex":
        result = Expression(SymbolStandardForm, expr).format(evaluation, SymbolTeXForm)
    elif format == "error":
        # We may do fancier things in the future.
        if isinstance(expr, String):
            return expr.value
        result = expr.format(evaluation, SymbolOutputForm)
    elif format == "unformatted":
        if (
            expr_head is PyMathicsGraph
            and hasattr(expr, "G")
            and drawing_available["matplotlib"]
        ):
            drawing_queue.put((draw_network_graph, expr.G))
        result = expr.format(evaluation, SymbolOutputForm)
    else:
        raise ValueError

    try:
        boxes = result.to_text(evaluation=evaluation)
    except BoxError:
        boxes = None
        if not hasattr(evaluation, "seen_box_error"):
            evaluation.seen_box_error = True
            evaluation.message(
                "General",
                "notboxes",
                Expression(SymbolFullForm, result).evaluate(evaluation),
            )
    return boxes


def get_asymptote():
    global _asymptote_checked, asymptote_graph
    if not _asymptote_checked:
        _asymptote_checked = True
        try:
            from mathicsscript.asymptote import Asy

            asymptote_graph = Asy(show_help=False)
            asymptote_graph.size(200)
        except Exception:  # noqa: BLE001
            asymptote_graph = None
    return asymptote_graph


def get_pyplot():
    global plt, _pyplot_checked
    if not _pyplot_checked:
        _pyplot_checked = True
        if drawing_available["matplotlib"]:
            try:
                plt = importlib.import_module("matplotlib.pyplot")
            except ImportError:
                pass
    return plt


def get_mp_image():
    global mp_image, _mp_image_checked
    if not _mp_image_checked:
        _mp_image_checked = True
        if drawing_available["matplotlib"]:
            try:
                mp_image = importlib.import_module("matplotlib.image")
            except ImportError:
                pass
    return mp_image


def get_svg2png():
    global svg2png, _svg2png_checked
    if not _svg2png_checked:
        _svg2png_checked = True
        if drawing_available["cairosvg"]:
            try:
                svg2png = importlib.import_module("cairosvg").svg2png
            except ImportError:
                pass
    return svg2png


cached_pair = None


def hierarchy_pos(
    G, root=None, width=1.0, vert_gap=0.2, vert_loc=0, leaf_vs_root_factor=0.5
):
    """Position nodes in tree layout. The root is at the top.

    Based on Joel's answer at https://stackoverflow.com/a/29597209/2966723,
    but with some modifications.

    There are two basic approaches we think of to allocate the horizontal
    location of a node.

    - Top down: we allocate horizontal space to a node.  Then its ``k``
      descendants split up that horizontal space equally.  This tends to result
      in overlapping nodes when some have many descendants.
    - Bottom up: we allocate horizontal space to each leaf node.  A node at a
      higher level gets the entire space allocated to its descendant leaves.
      Based on this, leaf nodes at higher levels get the same space as leaf
      nodes very deep in the tree.

    We use use both of these approaches simultaneously with ``leaf_vs_root_factor``
    determining how much of the horizontal space is based on the bottom up
    or top down approaches.  ``0`` gives pure bottom up, while 1 gives pure top
    down.

    From EoN (Epidemics on Networks): a fast, flexible Python package
    for simulation, analytic approximation, and analysis of epidemics
    on networks
    https://joss.theoj.org/papers/10.21105/joss.01731

    :Arguments:

    Parameters
    ----------
    G : NetworkX graph or list of nodes
        A position will be assigned to every node in G.
        The graph must be a tree.

    root : the root node of the tree

    - if the tree is directed and this is not given, the root will be found and used
    - if the tree is directed and this is given, then the positions will be
      just for the descendants of this node.
    - if the tree is undirected and not given, then a random choice will be used.

    width : horizontal space allocated for this branch - avoids overlap with other branches

    vert_gap : gap between levels of hierarchy

    vert_loc : vertical location of root

    leaf_vs_root_factor : used in calculating the _x_ coordinate of a leaf

    xcenter : horizontal location of root

    Examples
    --------
    >>> G = nx.binomial_tree(3)
    >>> nx.draw(G, pos=nx.hierarchy_layout(G, root=0))

    As the number of nodes gets large, the node size and node labels
    may need to be adjusted. The following shows how the minimum
    separation between nodes can be used to adjust node sizes.

    >>> G = nx.full_rary_tree(2, 127)
    >>> pos, min_sep = nx.hierarchy_layout_with_min_sep(G, root=0)
    >>> nx.draw(G, pos=pos, node_size=min_sep * 1500)

    Also see the NetworkX drawing examples at
    https://networkx.org/documentation/latest/auto_examples/index.html

    """
    if not nx.is_tree(G):
        raise TypeError("cannot use hierarchy_pos on a graph that is not a tree")

    global cached_pair
    if cached_pair is not None:
        return cached_pair

    # These get swapped if tree edge directions point to the root.
    descendants = nx.descendants
    out_degree = G.out_degree if hasattr(G, "out_degree") else G.degree
    neighbors = G.neighbors

    if root is None:
        if isinstance(G, nx.DiGraph):
            zero_outs = [n for n in G.out_degree() if n[1] == 0]
            if len(zero_outs) == 1 and len(G) > 2:
                # We unequivocally have a directed that points from leave to the root.
                # The case where we have a one or two node graph is ambiguous.
                root = list(nx.topological_sort(G))[-1]
                # Swap motion functions
                descendants = nx.ancestors
                out_degree = G.in_degree
                neighbors = G.predecessors
            else:
                root = next(
                    iter(nx.topological_sort(G))
                )  # allows back compatibility with nx version 1.11
                # root = next(nx.topological_sort(G))
        else:
            root = random.choice(list(G.nodes))

    def _hierarchy_pos(
        G,
        root,
        leftmost,
        width,
        leafdx=0.2,
        vert_gap=0.2,
        vert_loc=0,
        xcenter=0.5,
        rootpos=None,
        leafpos=None,
        parent=None,
    ):
        """
        see hierarchy_pos docstring for most arguments

        pos: a dict saying where all nodes go if they have been assigned
        parent: parent of this branch. - only affects it if non-directed

        """

        if rootpos is None:
            rootpos = {root: (xcenter, vert_loc)}
        else:
            rootpos[root] = (xcenter, vert_loc)
        if leafpos is None:
            leafpos = {}

        children = list(neighbors(root))
        leaf_count = 0
        if not isinstance(G, nx.DiGraph) and parent is not None:
            children.remove(parent)
        if len(children) != 0:
            rootdx = width / len(children)
            nextx = xcenter - width / 2 - rootdx / 2
            for child in children:
                nextx += rootdx
                rootpos, leafpos, newleaves = _hierarchy_pos(
                    G,
                    child,
                    leftmost + leaf_count * leafdx,
                    width=rootdx,
                    leafdx=leafdx,
                    vert_gap=vert_gap,
                    vert_loc=vert_loc - vert_gap,
                    xcenter=nextx,
                    rootpos=rootpos,
                    leafpos=leafpos,
                    parent=root,
                )
                leaf_count += newleaves

            leftmostchild = min((x for x, y in [leafpos[child] for child in children]))
            rightmostchild = max((x for x, y in [leafpos[child] for child in children]))
            leafpos[root] = ((leftmostchild + rightmostchild) / 2, vert_loc)
        else:
            leaf_count = 1
            leafpos[root] = (leftmost, vert_loc)
        #        pos[root] = (leftmost + (leaf_count-1)*dx/2., vert_loc)
        #        print(leaf_count)
        return rootpos, leafpos, leaf_count

    xcenter = width / 2.0
    if isinstance(G, nx.DiGraph):
        leafcount = len(
            [node for node in descendants(G, root) if out_degree(node) == 0]
        )
    elif isinstance(G, nx.Graph):
        leafcount = len(
            [
                node
                for node in nx.node_connected_component(G, root)
                if G.degree(node) == 1 and node != root
            ]
        )

    rootpos, leafpos, _leaf_count = _hierarchy_pos(
        G,
        root,
        0,
        width,
        leafdx=width * 1.0 / leafcount,
        vert_gap=vert_gap,
        vert_loc=vert_loc,
        xcenter=xcenter,
    )
    pos = {}
    for node in rootpos:
        pos[node] = (
            leaf_vs_root_factor * leafpos[node][0]
            + (1 - leaf_vs_root_factor) * rootpos[node][0],
            leafpos[node][1],
        )

    xmax = max(x for x, y in pos.values())
    y_dict: dict[int, set] = {}
    for node in pos:
        x, y = pos[node] = (pos[node][0] * width / xmax, pos[node][1])
        y_dict[y] = y_dict.get(y, set())
        y_dict[y].add(x)

    min_sep = xmax
    for y, x in y_dict.items():
        x_sorted = sorted(x)
        n = len(x_sorted) - 1
        if n <= 0:
            continue
        min_sep = min([x_sorted[i + 1] - x_sorted[i] for i in range(n)] + [min_sep])
    cached_pair = pos, min_sep
    return cached_pair


ASY_BLOCK_RE: Final[re.Pattern] = re.compile(
    r"\s*\\begin\{asy\}(.*?)\s*\\end\{asy\}\s*",
    re.DOTALL,
)


def spiral_equidistant_layout(G, **kwargs):
    kwargs.setdefault("equidistant", True)
    return nx.spiral_layout(G, **kwargs)


def strip_asy_block(asy_str: str) -> str:
    """Strip \\begin{asy} and \\end{asy} markers with optional whitespace/newlines."""
    match = ASY_BLOCK_RE.fullmatch(asy_str)
    if match is None:
        raise ValueError(
            "Expected string to start with \\begin{asy} and end with \\end{asy}"
        )
    return match.group(1)


def tree_layout(G):
    global node_size
    root = G.root if hasattr(G, "root") else None
    pos, min_sep = hierarchy_pos(G, root=root)
    node_size = min_sep * 2000
    return pos


NETWORKX_LAYOUTS = {
    "circular": nx.circular_layout,
    "kamada_kawai": nx.kamada_kawai_layout,
    "multipartite": nx.multipartite_layout,
    "planar": nx.planar_layout,
    "random": nx.random_layout,
    "shell": nx.shell_layout,
    "spectral": nx.spectral_layout,
    "spiral": nx.spiral_layout,
    "spiral_equidistant": spiral_equidistant_layout,
    "spring": nx.spring_layout,
    "tree": tree_layout,
}

LAYOUT_DENSITY_EXPONENT = {"circular": 0.9, "spiral_equidistant": 0.7, "spiral": 0.6}


def clamp(value, min=-math.inf, max=math.inf):
    if value <= min:
        return min
    if value >= max:
        return max
    return value


DEFAULT_NODE_SIZE = 300.0
DEFAULT_POINT_SIZE = 16


def harmonize_parameters(G, draw_options: dict):

    global node_size
    graph_layout = G.graph_layout if hasattr(G, "graph_layout") else ""

    if graph_layout == "tree":
        # Call this to compute node_size. Cache the
        # results
        tree_layout(G)
        draw_options["node_size"] = node_size
    elif graph_layout in ["circular", "spiral", "spiral_equidistant"]:
        exponent = LAYOUT_DENSITY_EXPONENT[graph_layout]
        node_size = draw_options["node_size"] = (2 * DEFAULT_NODE_SIZE) / (
            len(G) + 1
        ) ** exponent
        # print("XX", node_size, exponent)

    if draw_options.get("with_labels", False):
        draw_options["edgecolors"] = draw_options.get("edgecolors", "black")
        draw_options["node_color"] = draw_options.get("node_color", "white")

    if "width" not in draw_options:
        width = clamp(node_size / DEFAULT_NODE_SIZE, min=0.15)
        draw_options["width"] = width

    if "font_size" not in draw_options:
        # FIXME: should also take into consideration max width of label.
        font_size = clamp(
            int((node_size * DEFAULT_POINT_SIZE) / DEFAULT_NODE_SIZE), min=1, max=18
        )
        draw_options["font_size"] = font_size
