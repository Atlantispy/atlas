"""Text steps shared by the heat modules that derive their code from a pinned source file."""
import ast


def read_source(path):
    """The file as UTF-8 text with CRLF line endings normalised, so digests match on every checkout."""
    return path.read_bytes().decode('utf8').replace('\r\n', '\n')


def replace_exact(source, edits):
    """Apply each (label, before, after) edit in order; each before must occur exactly once when applied."""
    result = source
    for label, before, after in edits:
        if result.count(before) != 1:
            raise ValueError('source-text anchor missing or ambiguous: '+label)
        result = result.replace(before, after, 1)
    return result


def function_text(source, name):
    """The source text of the top-level function name, with a trailing newline."""
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name == name]
    return ast.get_source_segment(source, nodes[0])+'\n'
