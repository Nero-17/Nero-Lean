"""Only pass explicitly requested definitions and their transitive requirements."""
from graphlib import TopologicalSorter

def validate(records):
    graph = {}
    for key, item in records.items():
        for field in ('version','text','scope','source'):
            if not isinstance(item.get(field),str) or not item[field].strip():
                raise ValueError(f'{key}: missing {field}')
        graph[key] = item.get('requires',[])
        if not isinstance(graph[key],list) or any(x not in records for x in graph[key]):
            raise ValueError('missing definition')
    TopologicalSorter(graph).prepare()

def select(records, keys):
    result = {}
    def visit(key):
        if key not in result:
            for dep in records[key].get('requires',[]):
                visit(dep)
            result[key] = records[key]
    for key in keys:
        visit(key)
    return result
