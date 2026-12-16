"""Private #14865 ordering. Face ordinals, never physical IDs, are returned."""
from collections import deque, defaultdict
from heapq import heapify, heappop, heappush
import numpy as np
from atlas_tectonics._private.integration.heat.low_geometry_kernel import _check

def region_order(a, cancel):
    pairs = defaultdict(list)
    adjacency = [dict() for _ in a.cells]
    weight = [0]*len(a.cells)
    count = 0
    for j, (i,k) in enumerate(zip(a.first,a.last,strict=True)):
        if j%1024 == 0:
            _check(cancel)
        if i == k:
            continue
        u,v = sorted((int(i),int(k)))
        pairs[u,v].append(count)
        count += 1
        weight[u] += 6
        weight[v] += 6
    for j, ((u,v),faces) in enumerate(pairs.items()):
        if j%1024 == 0:
            _check(cancel)
        adjacency[u][v] = adjacency[v][u] = 6*len(faces)
    for i,adj in enumerate(adjacency):
        if i%1024 == 0:
            _check(cancel)
        adjacency[i] = dict(sorted(adj.items()))

    def bfs(seed, graph, unseen):
        q = deque([(seed,0)])
        unseen.remove(seed)
        seq = []
        far, depth = seed,0
        while q:
            if len(seq)%1024 == 0:
                _check(cancel)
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
                _check(cancel)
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
                _check(cancel)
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
        _check(cancel)
        emit,part = stack.pop()
        if emit:
            for j,key in enumerate(part):
                if j%1024==0:
                    _check(cancel)
                order.extend(pairs[key])
        elif len(part)==2:
            order.extend(pairs.get(tuple(sorted(part)),()))
        elif len(part)>2:
            stack.extend(reversed(split(part)))
    return np.asarray(order,dtype=np.int32)
