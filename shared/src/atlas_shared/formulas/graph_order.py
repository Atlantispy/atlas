"""Deterministic weighted nested dissection for undirected graphs."""
from collections import deque
from heapq import heapify, heappop, heappush
from numbers import Integral


def _integer(value):
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError('graph weights and node indices must be integers')
    return int(value)


def dissect_edge_order(node_weights, edge_weights, *, check=None):
    """Return canonical edges, placing separators after both child partitions."""
    def poll():
        if check is not None:
            check()

    weight = []
    for j, value in enumerate(node_weights):
        if j % 1024 == 0:
            poll()
        value = _integer(value)
        if value < 0:
            raise ValueError('negative node weight')
        weight.append(value)
    if not edge_weights:
        return []
    adjacency = [{} for _ in weight]
    for j, ((u, v), size) in enumerate(edge_weights.items()):
        if j % 1024 == 0:
            poll()
        u, v, size = _integer(u), _integer(v), _integer(size)
        if not 0 <= u < v < len(weight) or not weight[u] or not weight[v] or size <= 0:
            raise ValueError('expected a positive edge joining two active nodes in ascending order')
        adjacency[u][v] = adjacency[v][u] = size
    for i,adj in enumerate(adjacency):
        if i%1024 == 0:
            poll()
        adjacency[i] = dict(sorted(adj.items()))

    def bfs(seed, graph, unseen):
        q = deque([(seed,0)])
        unseen.remove(seed)
        seq = []
        far, depth = seed,0
        while q:
            if len(seq)%1024 == 0:
                poll()
            u,d = q.popleft()
            if d > depth or (d == depth and u < far):
                far, depth = u,d
            seq.append(u)
            for v in graph[u]:
                if v in unseen:
                    unseen.remove(v)
                    q.append((v,d+1))
        return seq,far

    def split(nodes):
        graph = {u:{v:w for v,w in adjacency[u].items() if v in nodes} for u in sorted(nodes)}
        unseen = set(nodes)
        components = []
        for u in graph:
            if u in unseen:
                components.append(set(bfs(u,graph,unseen)[0]))
        if len(components)>1:
            return [(False,c) for c in components]
        seed = min(nodes,key=lambda u:(len(graph[u]),u))
        far = bfs(seed,graph,set(nodes))[1]
        seq = bfs(far,graph,set(nodes))[0]
        W = sum(weight[u] for u in nodes)
        running = 0
        best = None
        for k,u in enumerate(seq[:-1],1):
            if k%1024 == 0:
                poll()
            running += weight[u]
            option = (abs(2*running-W),k,running)
            if best is None or option < best:
                best = option
        imbalance,k,total = best
        A = set(seq[:k])
        if not 3*W <= 10*total <= 7*W:
            hub = min(nodes,key=lambda u:(-weight[u],u))
            if abs(2*weight[hub]-W) < imbalance:
                A,total = {hub},weight[hub]
        lo = min(3*W,10*total,10*(W-total))
        hi = 10*W-lo
        side = {u:int(u not in A) for u in graph}
        sizes = [len(A),len(nodes)-len(A)]
        work = [total,W-total]
        gain = {u:sum(w if side[v]!=side[u] else -w for v,w in graph[u].items()) for u in graph}
        heap = [(-g,u) for u,g in gain.items()]
        heapify(heap)
        deferred = [set(),set()]
        moves = []
        reduction = 0
        optimum = (0,0,0)
        visits = 0
        while heap:
            visits += 1
            if visits%1024 == 0:
                poll()
            neg,u = heappop(heap)
            if u not in gain or -neg!=gain[u]:
                continue
            s = side[u]
            t = 1-s
            if sizes[s]<=1 or not lo <= 10*(work[t]+weight[u]) <= hi:
                deferred[s].add(u)
                continue
            reduction += gain.pop(u)
            moves.append(u)
            sizes[s] -= 1
            sizes[t] += 1
            work[s] -= weight[u]
            work[t] += weight[u]
            side[u] = t
            optimum = max(optimum,(reduction,-abs(work[0]-work[1]),-len(moves)))
            for v,w in graph[u].items():
                if v in gain:
                    gain[v] += 2*w if side[v]==s else -2*w
                    if v not in deferred[side[v]]:
                        heappush(heap,(-gain[v],v))
            # Only t grew. Previously blocked moves out of t can become legal.
            for v in deferred[t]:
                heappush(heap,(-gain[v],v))
            deferred[t].clear()
        if optimum[0]>0:
            A.symmetric_difference_update(moves[:-optimum[2]])
        B = nodes-A
        cut = sorted((min(u,v),max(u,v)) for u in A for v in graph[u] if v in B)
        return [(False,A),(False,B),(True,cut)]

    stack = [(False,{i for i,w in enumerate(weight) if w})]
    order = []
    while stack:
        poll()
        emit,part = stack.pop()
        if emit:
            for j,key in enumerate(part):
                if j%1024==0:
                    poll()
                order.append(key)
        elif len(part)==2:
            u, v = sorted(part)
            if v in adjacency[u]:
                order.append((u, v))
        elif len(part)>2:
            stack.extend(reversed(split(part)))
    return order
