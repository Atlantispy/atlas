"""Signed polygon quadrature, local HHO reconstruction and scalar wall traces.

The cell space is P2, the reconstruction is P3 and each face has six P2
coefficients. All offsets are formed before converting to floating point.
"""
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations_with_replacement, pairwise
import math
import operator
from struct import pack
import sys
from types import SimpleNamespace as NS

import gmpy2 as g
import numpy as np
from scipy.special import roots_legendre

from atlas_shared.exact.exact_arithmetic import mpfr_key
from . import functionals_kernel as F, mpfr_lu
from .endpoint_assembly_inventory import shape_tuple
from .finish_arithmetic import _mul_interval
from .low_geometry_kernel import _check

BITS = 160
_BLOCK = 16
RC, COND, NULL = 1e-4, 1e4, 1e-10
HALF = math.ulp(300.) / 2


class Refused(ArithmeticError):
    """The private high order path could not qualify this solve."""


# Monomials in degree order. Products of P2 and P3 require degree five.
powers = [tuple(c.count(k) for k in range(3)) for d in range(6)
          for c in combinations_with_replacement(range(3),d)]
exp, ex = powers[:10], powers[:20]


def index_sum(a,b):
    return powers.index(tuple(x+y for x,y in zip(a,b,strict=True)))


gram = np.array([[index_sum(e,t) for t in ex] for e in exp])
grad = np.zeros((3,10,19),int)
for j,e in enumerate(ex[1:]):
    for k,n in enumerate(e):
        if n:
            v = list(e)
            v[k] -= 1
            grad[k,exp.index(tuple(v)),j] = n
hess = np.array([[grad[k,:,:9]@grad[l,1:] for l in range(3)] for k in range(3)])
# Sparse views from grad/hess; ascending r matches dense xyz (j=13: r=5,6,8) dot order.
_GRAD_NZ = tuple(tuple((r,j,int(grad[k,r,j])) for r in range(10) for j in range(19) if grad[k,r,j])
                 for k in range(3))
_GRAD_BY_J = tuple(tuple((r,k,int(grad[k,r,j])) for r in range(10) for k in range(3) if grad[k,r,j])
                   for j in range(19))
_HESS_BY_J = tuple((j,tuple((r,tuple((k,axis,int(hess[k,axis,r,j])) for k in range(3) for axis in range(3)
                                    if hess[k,axis,r,j]))
                            for r in range(10) if hess[:,:,r,j].any()))
                   for j in range(19) if hess[:,:,:,j].any())
parents = []
for e in powers[4:]:
    v = list(e)
    k = next(k for k,n in enumerate(v) if n)
    v[k] -= 1
    parents.append((powers.index(tuple(v)),k))


def values(X,n):
    t = np.empty((len(X),n),X.dtype)
    t[:,0] = g.mpfr(1,BITS) if X.dtype == object else 1     # compiled products need an MPFR number in every entry
    t[:,1:4] = X
    for j,(prev,k) in enumerate(parents[:n-4],4):
        t[:,j] = t[:,prev]*X[:,k]
    return t

def _rule(hp):
    if not hp:
        x, w = roots_legendre(4)
        return (1+x)/2, w/2
    # Newton iteration in the working precision, ascending nodes on [0,1].
    nodes, weights = [], []
    for i in range(4):
        x = g.mpfr(-math.cos(math.pi*(i+.75)/4.5))
        for _ in range(60):
            p = (35*x**4-30*x*x+3)/8
            dp = (35*x**3-15*x)/2
            dx = p/dp
            x -= dx
            if abs(dx) < g.mpfr(2)**(8-BITS):
                break
        dp = (35*x**3-15*x)/2
        nodes.append((x+1)/2)
        weights.append(1/((1-x*x)*dp*dp))
    return np.array(nodes,object), np.array(weights,object)


def _split(p):
    hi = np.asarray(p,float)
    return hi, np.array([float(q-g.mpq(float(x))) for q,x in zip(p,hi,strict=True)])


def _point(row):
    return tuple(g.mpq(int(a,16),int(b,16)) for a,b in row)


axes = range(3)
pairs = tuple(combinations_with_replacement(axes,2))


def _symmetric(entries):
    a = np.empty((3,3),object)
    for (i,j),v in zip(pairs,entries,strict=True):
        a[i,j] = a[j,i] = v
    return a


class _Ambiguous(Exception):
    pass


class _Directed(F.K.Arithmetic):
    def __init__(self):
        super().__init__(256)
        self.third = self.point(g.mpq(1,3))
        self.twelfth = self.point(g.mpq(1,12))
        self.rn160 = g.context(precision=BITS,round=g.RoundToNearest)

    def mul(self,a,b):
        return _mul_interval(*a,*b,self.down.mul,self.up.mul)

    def div(self,a,b):
        if b[0] <= 0:
            raise _Ambiguous('denominator')
        return (self.down.div(a[0],b[1 if a[0]>=0 else 0]),
                self.up.div(a[1],b[0 if a[1]>=0 else 1]))

    def dot(self,a,b):
        x,y,z = (self.mul(i,j) for i,j in zip(a,b,strict=True))
        return self.add(self.add(x,y),z)

    def pinch(self,x,hp=False):
        # Equal rounded endpoints certify the cast. Rational zero always maps to +0.
        a,b = x
        if a == b == 0:
            return g.mpfr(0,BITS,self.rn160) if hp else 0.
        if hp:
            u,v = g.mpfr(a,BITS,self.rn160),g.mpfr(b,BITS,self.rn160)
            finite = g.is_finite
        else:
            with self.near:
                u,v = float(a),float(b)
            finite = math.isfinite
        if finite(u) and finite(v) and u == v and (u or a>0 or b<0):
            return u
        raise _Ambiguous

    def split(self,q):
        h = self.pinch(q)
        return h,self.pinch(self.sub(q,(h,h)))


def _chart(f):
    i,b = sorted((a for a in axes if a!=f.k),key=lambda a:-f.C[a,a])
    if f.C[i,i]<=0:
        raise Refused(('singular face chart',f.j))
    r = f.C[i,b]/f.C[i,i]
    return i,b,f.k,r,f.C[i,i],f.C[b,b]-r*f.C[i,b]


class _Face(NS):
    def _ensure_exact(self):
        if not hasattr(self,'C'):
            _check(self.cancel)
            total = [g.mpq(0)]*6
            for tri,av in self.fan:
                _check(self.cancel)
                w = self.orient*F.dot(av,self.a)
                t = tuple(map(sum,zip(*tri,strict=True)))
                for k,(i,j) in enumerate(pairs):
                    total[k] += w*(sum(v[i]*v[j] for v in tri)+t[i]*t[j])
            den = 24*F.dot(self.a,self.a)
            self.C = _symmetric(x/den for x in total)
            self.chart = _chart(self)
            del self.fan
        return self.C


def _recover(exc,cancel):
    # Only an undecided cast or an MPFR trap can select the rational path.
    if not isinstance(exc,_Ambiguous) and type(exc).__module__.split('.')[0] != 'gmpy2':
        raise exc
    _check(cancel)


def _small(q):
    n,d,dyadic = shape_tuple(q,g.mpq)
    return dyadic and max(n,d)<=64


def _face(raw,j,linked,I,cancel):
    if type(raw) is tuple:
        p,a,ring,owner_count,role,kind = raw
        if not ring or owner_count!=len(linked):
            raise Refused(('polygon and owners required',j))
    else:
        if not raw.get('vertices_m') or len(raw.get('owners',()))!=len(linked):
            raise Refused(('polygon and owners required',j))
        a,p = _point(raw['area_vector_m2']),_point(raw['centroid_m'])
        ring = None
        role = raw.get('geometry_kind','unspecified'),raw.get('boundary_role','unspecified')
        kind = raw.get('kind')
    k = max(axes,key=lambda i:abs(a[i]))
    if not a[k]:
        raise Refused(('zero face area',j))
    if ring is None:
        ring = tuple(map(_point,raw['vertices_m']))
    off = [F.sub(t,p) for t in ring]
    edges = [F.sub(t,ring[0]) for t in ring[1:]]
    fan = []
    for n,(u,v) in enumerate(pairwise(edges),1):
        _check(cancel)
        fan.append(((off[0],off[n],off[n+1]),F.cross(u,v)))
    area = tuple(sum(av[i] for _,av in fan) for i in axes)
    orient = 1 if (area[k]>0)==(a[k]>0) else -1
    if area != tuple(orient*2*x for x in a):
        raise ValueError('Polygon area does not match declared face area')
    f = _Face(j=j,a=a,p=p,k=k,ring=ring if len(linked)==1 else None,fan=fan,orient=orient,wall=len(linked)==1,
             role=role,kind=kind,panels={},cancel=cancel,
             tri=[(t,orient*av[k]/(2*a[k])) for t,av in fan if av[k]])
    # The exact route is cheap for small dyadic boxes, whose chart axes often tie.
    f.small = len(ring)==4 and all(_small(x) for row in (a,p,*ring) for x in row)
    if f.small:
        f._ensure_exact()
    else:
        try:
            _interval_face(f,edges,off[0],I)
        except (_Ambiguous,ArithmeticError) as exc:
            _recover(exc,cancel)
            f._ensure_exact()
    return f


def _interval_face(f,edges,d,I):
    add,mul,sub,div = I.add,I.mul,I.sub,I.div
    f.ai = tuple(map(I.point,f.a))
    f.pi = tuple(map(I.point,f.p))
    f.square = I.dot(f.ai,f.ai)
    normaliser = div(I.point(g.mpq(f.orient,2)),f.square)
    third,twelfth = I.third,I.twelfth
    d = tuple(map(I.point,d))
    mu,T = [(I.zero,I.zero)]*3,[(I.zero,I.zero)]*6
    u = tuple(map(I.point,edges[0]))
    for (_,av),edge in zip(f.fan,edges[1:],strict=True):
        _check(f.cancel)
        v = tuple(map(I.point,edge))
        w = mul(normaliser,I.dot(tuple(map(I.point,av)),f.ai))
        s = [add(u[i],v[i]) for i in axes]
        for i in axes:
            mu[i] = add(mu[i],mul(w,s[i]))
        for n,(i,j) in enumerate(pairs):
            term = add(add(mul(u[i],u[j]),mul(v[i],v[j])),mul(s[i],s[j]))
            T[n] = add(T[n],mul(w,term))
        u = v
    mu = [mul(third,x) for x in mu]
    # Shift the fan back to the issued centroid. Keep all signed triangles.
    M = f.M = _symmetric(add(add(mul(twelfth,x),mul(d[i],mu[j])),
                            add(mul(mu[i],d[j]),mul(d[i],d[j])))
                        for x,(i,j) in zip(T,pairs,strict=True))
    i,b = sorted((a for a in axes if a!=f.k),key=lambda a:M[a,a][0],reverse=True)
    if M[i,i][0]<=max(M[b,b][1],0):
        raise _Ambiguous('axis')
    r = div(M[i,b],M[i,i])
    f.ic = i,b,f.k,r,M[i,i],sub(M[b,b],mul(r,M[i,b]))


def _frame(S):
    vals,U = np.linalg.eigh(S)
    if not (vals>0).all():
        raise Refused('nonpositive covariance')
    return (U/np.sqrt(vals)).T,bool(vals[-1]/vals[0]>=1e7)


def _star(cell,rows):
    """Each face's distance from the cell's metric point, times its area. That point sees every face."""
    at = tuple(map(F.mq,cell[1]))
    return [s*F.dot(f.a,F.sub(f.p,at)) for f,s in rows]


def _interval_cell(volume,rows,I,cancel,cell):
    add,mul,sub,div = I.add,I.mul,I.sub,I.div
    v = I.point(volume)
    if v[0]<=0:
        raise _Ambiguous('volume')
    sums = [(I.zero,I.zero)]*3
    for f,s in rows:
        _check(cancel)
        if not hasattr(f,'M'):
            # Mixed cells can still use a small neighbour's exact moment.
            f.ai = tuple(map(I.point,f.a))
            f.pi = tuple(map(I.point,f.p))
            f.M = _symmetric(I.point(f.C[i,j]) for i,j in pairs)
        w = I.dot(f.ai,f.pi)
        op = add if s==1 else sub
        for i in axes:
            sums[i] = op(sums[i],mul(w,f.pi[i]))
    four,five = mul(v,(4,4)),mul(v,(5,5))
    centre = [div(x,four) for x in sums]
    hi,lo = map(np.array,zip(*(I.split(q) for q in centre),strict=True))
    T,links = [(I.zero,I.zero)]*6,[]
    bent = False
    for f,s in rows:
        _check(cancel)
        off = tuple(map(sub,f.pi,centre))
        cone = I.dot(f.ai,off)
        if s==-1:
            cone = sub((I.zero,I.zero),cone)
        if cone[0]<=0<=cone[1]:
            raise _Ambiguous('cone')
        bent |= cone[1]<0
        for n,(i,j) in enumerate(pairs):
            T[n] = add(T[n],mul(add(f.M[i,j],mul(off[i],off[j])),cone))
        links.append((f,s,off,cone))
    S = _symmetric(I.pinch(div(x,five)) for x in T).astype(float)
    frame,hp = _frame(S)
    hp = hp or bent
    def cast(q):
        return I.pinch(q,hp)
    cones = heights = [cast(w) for *_,w in links]
    if bent:
        heights = _star(cell,rows)
        if min(heights)<=0:
            raise _Ambiguous('star height')     # the exact route refuses this cell by name
        heights = [g.mpfr(h,BITS,I.rn160) for h in heights]
    links = [(f,s,tuple(map(cast,o)),w,h) for (f,s,o,_),w,h in zip(links,cones,heights,strict=True)]
    return hi,lo,S,links,frame,hp


def _cell(cell,faces,I,cancel):
    """Centroid, covariance and links ``(face, sign, offset, cone, height)`` of one cell. ``cone`` is the signed
    one from the volume centroid, for integrals; ``height`` is the positive one that weights the face terms."""
    volume, _, ids, signs = cell[:4]
    volume = F.mq(volume)
    links = [(faces[j],sign) for j,sign in zip(ids,signs,strict=True)]
    if not (len(links)==6 and all(f.small for f,_ in links) and _small(volume)):
        try:
            return _interval_cell(volume,links,I,cancel,cell)
        except (_Ambiguous,ArithmeticError) as exc:
            _recover(exc,cancel)
    # The stored metric point can differ from the volume centroid.
    weights = [sign*F.dot(f.a,f.p) for f,sign in links]
    centre = tuple(sum(w*f.p[d] for w,(f,_) in zip(weights,links,strict=True))/(4*volume)
                   for d in range(3))
    covariance = np.zeros((3,3),object)
    cones = []
    for f,sign in links:
        _check(cancel)
        off = F.sub(f.p,centre)
        cone = sign*F.dot(f.a,off)
        covariance += (f._ensure_exact()+np.outer(off,off))*cone
        cones.append((f,sign,off,cone))
    heights = [cone for *_,cone in cones]
    bent = min(heights)<=0
    if bent:
        # The centroid lies on or behind a face.
        heights = _star(cell,((f,s) for f,s,*_ in cones))
        if min(heights)<=0:
            raise Refused(('nonpositive star height',ids[heights.index(min(heights))]))
    S = np.array(covariance/(5*volume),float)
    frame,hp = _frame(S)
    hp = hp or bent         # signed cones cancel, and a height can be tiny
    cast = g.mpfr if hp else float
    with g.context(precision=BITS if hp else 53,round=g.RoundToNearest):
        links = [(f,s,tuple(map(cast,o)),cast(w),cast(h)) for (f,s,o,w),h in zip(cones,heights,strict=True)]
    return *_split(centre),S,links,frame,hp


def _panel(f,hp,I):
    if hp not in f.panels:
        if hasattr(f,'ic'):
            try:
                f.panels[hp] = _panel_data(f,hp,I)
            except (_Ambiguous,ArithmeticError) as exc:
                _recover(exc,f.cancel)
        if hp not in f.panels:
            f.panels[hp] = _panel_data(f,hp,None)
    return f.panels[hp]


def _panel_data(f,hp,I):
    if I:
        i,b,k,r,c0,c1 = f.ic
        def cast(q):
            return I.pinch(q,hp)
        c0,c1,square = map(cast,(c0,c1,f.square))
    else:
        f._ensure_exact()
        i,b,k,r,c0,c1 = f.chart
        cast = g.mpfr if hp else float
    with g.context(precision=BITS if hp else 53,round=g.RoundToNearest):
        if not I:
            c0,c1,square = map(cast,(c0,c1,F.dot(f.a,f.a)))
        if min(c0,c1,square)<=0:
            raise Refused(('degenerate panel',f.j))
        targets = []
        convert = g.mpfr if hp else float
        zero = None
        if I and len(f.tri)==1:
            # About its centroid, a triangle's residuals sum to zero and are orthogonal to its t[i].
            # So if two corners share t[i], the third residual is exactly zero, which a wide interval cannot show.
            (u,v,w),_ = f.tri[0]
            zero = u if v[i]==w[i] else v if u[i]==w[i] else w if u[i]==v[i] else None
        def residual_of(t):
            if t is zero:
                return cast((0,0))
            return cast(I.sub(I.point(t[b]),I.mul(r,I.point(t[i])))) if I else convert(t[b]-r*t[i])
        def corner(t,seen):
            return seen if t is seen[0] else (t,tuple(map(convert,t)),residual_of(t))
        new = first = prev = (None,)*3
        for (va,vb,vc),frac in f.tri:
            _check(f.cancel)
            first,middle,prev = corner(va,first),corner(vb,prev),corner(vc,new)
            _,xyz,residual = zip(first,middle,prev,strict=True)
            targets.append((xyz,residual,convert(frac)))
        return i,b,k,c0,c1,square,tuple(map(convert,f.a)),tuple(targets)


class _Basis:
    def __init__(self,hp,cancel,I):
        self.interval = I
        self.dtype = object if hp else float
        self.cast = g.mpfr if hp else float
        self.sqrt = g.sqrt if hp else math.sqrt
        self.cancel = cancel
        self.faces = {}
        self._stiffness = None
        if not hp:
            self.grad = grad.astype(self.dtype)
            self.hess = hess.reshape(9,-1).astype(self.dtype)
        s,w = _rule(hp)
        self.radial = np.array([w@(s**(d+2)) for d in range(6)])[list(map(sum,powers))]
        u,v = np.repeat(s,4),np.tile(s,4)
        self.bary = np.column_stack((1-u,u*(1-v),u*v))
        self.w = 2*u*np.outer(w,w).ravel()

    def close(self):
        if self._stiffness is not None:
            self._stiffness.close()
            self._stiffness = None

    def arr(self,x):
        return np.array([self.cast(t) for t in x],dtype=self.dtype)

    def solve(self,A,B):
        if self.dtype is float:
            return np.linalg.solve(A,B)
        if F.K._h3_module() is not None:
            from .compiled_stiffness import solve
            X = solve(A,B,BITS,lambda: _check(self.cancel))
            if X is not None:
                return X
        lu = mpfr_lu.factor([list(enumerate(row)) for row in A],precision=BITS,cancel=self.cancel)
        return np.array(mpfr_lu.solve_many(lu, B.T, cancel=self.cancel), object).T

    def matmul(self,A,B):
        if self.dtype is object and F.K._h3_module() is not None:
            from .compiled_stiffness import matmul
            X = matmul(A,B,BITS)
            if X is not None:
                return X
        return A@B

    def quadrature(self,f):
        if f.j in self.faces:
            return self.faces.pop(f.j)
        i,_,_,c0,c1,square,a,tris = _panel(f,self.dtype is object,self.interval)
        r0,r1,A = self.sqrt(c0),self.sqrt(c1),self.sqrt(square)
        y,uv,w = [],[],[]
        def pair(t,r,seen):
            return seen if t is seen[0] else (t,(t[i]/r0,r/r1))
        new = first = prev = (None,None)
        for (ta,tb,tc),(ra,rb,rc),frac in tris:
            _check(self.cancel)
            y.append(self.bary@np.array((ta,tb,tc),dtype=self.dtype))
            first,middle,prev = pair(ta,ra,first),pair(tb,rb,prev),pair(tc,rc,new)
            uv.append(self.bary@np.array((first[1],middle[1],prev[1]),dtype=self.dtype))
            w.append(self.w*frac)
        y,w = np.vstack(y),np.concatenate(w)
        u,v = np.vstack(uv).T
        chi = np.column_stack((np.full(len(u),self.cast(1),self.dtype),u,v,u*u,u*v,v*v))
        W = chi.T*w
        M = self.matmul(W,chi)
        p = NS(A=A, n=np.asarray(a,dtype=self.dtype)/A, w=w, y=y, M=M, W=W, project=self.solve(M,W))
        if not f.wall and f.remaining:
            self.faces[f.j] = p
        return p

    def build(self,links,frame,kappa,walls):
        hp = self.dtype is object
        B = np.array([self.arr(row) for row in frame])
        metric = B@B.T
        nf = len(links)
        nl = 10+6*nf
        rhs = np.full((19,nl),self.cast(0),self.dtype)  # compiled_stiffness needs an MPFR number in every entry
        moments = np.zeros(len(powers),self.dtype)
        tabs = []
        for pos,(f,s,off,cone,height) in enumerate(links):
            _check(self.cancel)
            f.remaining -= 1
            p = self.quadrature(f)
            if f.wall:
                walls[f.j] = _wall(f,p)
            x = (p.y+np.asarray(off,dtype=self.dtype))@B.T
            if hp and F.K._h3_module() is not None:
                from .compiled_stiffness import link_moments_and_T
                fused = link_moments_and_T(x,p.w,p.project,_PARENTS_PREV,_PARENTS_AXIS,20,BITS)
            else:
                fused = None
            if fused is None:
                mon = values(x,len(powers))
                moments += (self.matmul(p.w[None],mon)[0] if hp else p.w@mon)*cone
                T = self.matmul(p.project,mon[:,:20])
            else:
                link_mom,T = fused
                moments += link_mom*cone
            normal = (B@p.n)*s
            sl = slice(10+6*pos,16+6*pos)
            if hp:
                A = (p.M@T[:,:10]).T    # W mon, as T solves M T = W mon
                pA = p.A
                for j,col_nz in enumerate(_GRAD_BY_J):
                    (r0,d0),*tail = [(r,normal[k] if c==1 else normal[k]*c) for r,k,c in col_nz]
                    row = rhs[j,sl]
                    for q in range(6):
                        acc = d0*A[r0,q]
                        for r,d in tail:
                            acc = acc+d*A[r,q]
                        row[q] = acc*pA
            else:
                dn = (normal@self.grad.reshape(3,-1)).reshape(10,19)
                rhs[:,sl] = (dn.T@(mon[:,:10].T@p.W.T))*p.A
            tabs.append((p,sl,T,height/p.A))
        moments *= self.radial
        cross = moments[gram]
        M = cross[:,:10]
        m0 = M[:,0]/M[0,0]
        Cc = self.solve(M,cross[:,10:])
        # Each D_a maps a P3 coefficient vector to its P2 derivative.
        if hp:
            zero = g.mpfr(0,BITS)
            G = np.full((19,19),zero,object)
            for a,row_nz in enumerate(_GRAD_NZ):
                ma = metric[a]
                cols = []
                for col_nz in _GRAD_BY_J:
                    (r0,d0),*tail = [(r,ma[k] if c==1 else ma[k]*c) for r,k,c in col_nz]
                    cols.append((r0,d0,tail))
                for r_a,j_a,c_a in row_nz:
                    Mr,Gr = M[r_a],G[j_a]
                    for col,(r0,d0,tail) in enumerate(cols):
                        acc = Mr[r0]*d0
                        for r,d in tail:
                            acc = acc+Mr[r]*d
                        Gr[col] = Gr[col]+(acc if c_a==1 else acc*c_a)
            for j,rows_nz in _HESS_BY_J:
                row = rhs[j,:10]
                terms = []
                for r,kl_nz in rows_nz:
                    (k0,axis0,c0),*rest = kl_nz
                    d = metric[k0,axis0] if c0==1 else metric[k0,axis0]*c0
                    for k,axis,c in rest:
                        d = d+(metric[k,axis] if c==1 else metric[k,axis]*c)
                    terms.append((r,-d))
                (r0,nd0),*tail = terms
                for q in range(10):
                    acc = nd0*M[r0,q]
                    for r,nd in tail:
                        acc = acc+nd*M[r,q]
                    row[q] = acc
        else:
            dm = (metric@self.grad.reshape(3,-1)).reshape(3,10,19)
            G = sum(self.grad[a].T@(M@dm[a]) for a in range(3))
            lap = (metric.ravel()@self.hess).reshape(10,19)
            rhs[:,:10] = -lap.T@M
        R = self.solve(G,rhs)
        # J = D P - [0 I], P stacks the ten cell modes and ten cubic rows.
        D = np.empty((6*nf,20),self.dtype)
        WD = np.empty_like(D)
        diag = []
        for pos,(p,sl,T,d) in enumerate(tabs):
            if hp:
                _check(self.cancel)
            r = slice(6*pos,6*pos+6)
            D[r,:10] = T[:,:10]
            D[r,10:] = T[:,10:]-self.matmul(T[:,:10],Cc)
            W = p.M*(p.A/d)
            WD[r] = self.matmul(W,D[r])
            diag.append((sl,W))

        # Row-blocked products let cancellation interrupt object matrices while preserving dot order.
        def mul(A,B):
            if not hp or len(A)<=_BLOCK:
                return self.matmul(A,B)
            out = np.empty((len(A),B.shape[1]),self.dtype)
            for s in range(0,len(A),_BLOCK):
                _check(self.cancel)
                out[s:s+_BLOCK] = self.matmul(A[s:s+_BLOCK],B)
            return out

        # Block form keeps the identity out of dense object products.
        def times_P(X):
            Y = mul(X[:,10:],R[9:])
            Y[:,:10] += X[:,:10]
            return Y

        H = times_P(mul(D.T,WD))
        H[:,10:] -= WD.T
        GR = rhs if hp else mul(G,R)  # R solves G R = rhs
        GR[9:] += H[10:]
        scale = self.cast(kappa)
        if hp and F.K._h3_module() is not None:
            from .compiled_stiffness import Dispatcher
            if self._stiffness is None:
                self._stiffness = Dispatcher()
            out = self._stiffness.run(R,GR,H,WD,np.array([W for _,W in diag]),scale,BITS,_BLOCK,
                                      lambda: _check(self.cancel))
            if out is not None:
                return out, np.asarray(m0,float)
        K = mul(R.T,GR)
        K[:10] += H[:10]
        step = _BLOCK if hp else max(1,len(WD))
        for s in range(0,len(WD),step):
            if hp:
                _check(self.cancel)
            K[10+s:10+s+step] -= times_P(WD[s:s+step])
        for sl,W in diag:
            K[sl,sl] += W
        if not hp:
            K *= scale
            return K, np.asarray(m0,float)
        del D,WD,GR,H,rhs,diag,tabs
        out = np.empty((nl,nl))
        for s in range(0,nl,_BLOCK):
            _check(self.cancel)
            out[s:s+_BLOCK] = K[s:s+_BLOCK]*scale
            K[s:s+_BLOCK] = None
        for i in range(nl-1):       # K is symmetric; the two halves round apart, and compiled_stiffness keeps the upper
            out[i+1:,i] = out[i,i+1:]
        return out, np.asarray(m0,float)


def _wall(f,p):
    y,w = p.y.astype(float),p.w.astype(float)
    P = phi(y)
    mu = (w@P)/w.sum()
    c,lo = _split(f.p)
    return NS(c=c, lo=lo, mu=mu[3:], y=y, D=P-mu, normal=p.n.astype(float),
              project=p.project.astype(float), m=np.asarray(p.M[0]/p.M[0,0],float),
              role=f.role, ring=f.ring)


def _target_bytes(x):
    if isinstance(x,tuple):
        return tuple(map(_target_bytes,x))
    if isinstance(x,g.mpfr):
        return mpfr_key(x)
    return x if type(x) is int else pack('<d',x)


def _template_key(links,frame,hp,kappa,I):
    """Key every consumed panel operand, including the rounded chart residual."""
    if len(links)!=6 or any(f.wall or cone<=0 for f,_,_,cone,_ in links):
        return None
    return (hp,pack('<d',kappa),frame.tobytes(),
            tuple((s,_target_bytes((_panel(f,hp,I),off,cone))) for f,s,off,cone,_ in links))


def _key_bytes(value):
    # A key can outlive its decoded faces.
    size = sys.getsizeof(value)
    if type(value) is tuple:
        size += sum(map(_key_bytes,value))
    return size


class _FrontierLease:
    """Keep headroom for a moving cell boundary without resizing per face."""
    def __init__(self,lease):
        self.lease = lease

    def reserve_at_least(self,need):
        if need>self.lease.count:
            chunk = 256<<10
            self.lease.resize((need+chunk-1)//chunk*chunk)

    def trim(self,live):
        if not live or self.lease.count-live>512<<10:
            self.lease.resize(live)


class _Table(Sequence):
    def __getitem__(self, key):
        if isinstance(key, slice):
            return [self._item(i) for i in range(*key.indices(len(self)))]
        i = operator.index(key)
        if i < 0:
            i += len(self)
        if not 0 <= i < len(self):
            raise IndexError(key)
        return self._item(i)


def _ro(arr):
    arr.flags.writeable = False
    return arr


_PARENTS_PREV = _ro(np.array([prev for prev,_ in parents],np.int64))
_PARENTS_AXIS = _ro(np.array([axis for _,axis in parents],np.int64))


def _half_size(n):
    """Entries kept for a symmetric n x n matrix: _BLOCK rows at a time, each from its diagonal block to the right."""
    whole,rest = divmod(n,_BLOCK)
    return _BLOCK*(whole*n-_BLOCK*(whole*(whole-1)//2))+rest*rest


def _half(K):
    """The kept rows of K, in order."""
    return (K[s:s+_BLOCK,s:] for s in range(0,len(K),_BLOCK))


def _whole(kept,n):
    """K again, read-only. What was not kept is the mirror of what was."""
    K,start = np.empty((n,n)),0
    for s in range(0,n,_BLOCK):
        rows = min(_BLOCK,n-s)
        part = kept[start:start+rows*(n-s)].reshape(rows,n-s)
        K[s:,s:s+rows] = part.T
        K[s:s+rows,s:] = part
        start += part.size
    return _ro(K)


class _CellView:
    """Borrow a single cell outside the assembly and solve loops."""
    __slots__ = ('table', 'i')

    def __init__(self, table, i):
        self.table, self.i = table, i

    ids = property(lambda b: b.table.ids_view(b.i))
    m = property(lambda b: b.table.m[b.i])
    c = property(lambda b: b.table.c[b.i])
    lo = property(lambda b: b.table.lo[b.i])
    mu = property(lambda b: b.table.mu[b.i])
    hp = property(lambda b: bool(b.table.hp[b.i]))
    K = property(lambda b: b.table.K_view(b.i))


class _CellTable(_Table):
    """Flat per-cell arrays. Half of each symmetric stiffness block stays in the bound store."""

    def __init__(self, nc, inc_total, max_degree):
        self.inc_total, self.max_degree = inc_total, max_degree
        self.ids_ptr = np.zeros(nc+1, np.int64)
        self.ids_data = np.empty(inc_total, np.int32)
        self.m = np.empty((nc, 10))
        self.c, self.lo, self.mu = np.empty((nc, 3)), np.empty((nc, 3)), np.empty((nc, 6))
        self.hp = np.empty(nc, bool)
        self.k_off = np.empty(nc, np.int64)
        self.store = self.ram = None

    def bind(self, store):
        for arr in (self.ids_ptr, self.ids_data, self.m, self.c, self.lo, self.mu, self.hp, self.k_off):
            _ro(arr)
        self.store = store
        self.ram = store.ram_view(0, store.shape[0]) if store.is_ram else None

    def __len__(self):
        return len(self.hp)

    def _item(self, i):
        return _CellView(self, i)

    def ids_view(self, i):
        return self.ids_data[self.ids_ptr[i]:self.ids_ptr[i+1]]

    def K_view(self, i, cursor=None):
        start = int(self.k_off[i])
        n = 10+6*int(self.ids_ptr[i+1]-self.ids_ptr[i])
        stop = start+_half_size(n)
        if self.ram is not None:
            kept = self.ram[start:stop]
        elif cursor is not None:
            kept = cursor.block(start, stop)
        else:
            kept = self.store.read_slice(start, stop, max_copy_bytes=8*(stop-start))
        return _whole(kept, n)


def _build(geometry,conductivity,append,keys,budget,cancel,quad_live,wall_lease,cells,arms):
    view = getattr(geometry,'_indexed',None)
    record = None if view is not None else geometry.record()
    faces = {}
    walls = {}
    frontier = _FrontierLease(quad_live)
    live = 0
    templates = {}
    I = _Directed()
    for i,cell in enumerate(geometry._cells):
        _check(cancel)
        for j in cell[2]:
            _check(cancel)
            if j in faces:
                continue
            linked = geometry._incidence[j]
            if view is None:
                raw = record['faces'][j]
                n_vertices = len(raw.get('vertices_m',()))
            else:
                owned = view.face_geometry(j,rational=g.mpq)
                raw = owned.value
                n_vertices = len(raw[2])
            cost = 8192+6144*max(1,n_vertices-2)
            live += cost
            frontier.reserve_at_least(live)
            faces[j] = _face(raw,j,linked,I,cancel)
            faces[j]._live_bytes = cost
            faces[j]._prec_mask = 0
            if view is not None:
                del owned,raw
            faces[j].remaining = len(linked)
        hi,lo,S,links,frame,hp = _cell(cell,faces,I,cancel)
        # The template key itself can populate a second precision panel.
        if hp:
            for idx in range(len(links)):
                f = links[idx][0]
                if not f._prec_mask:
                    extra = 36864*max(1,len(f.tri))
                    f._prec_mask = 2
                    f._live_bytes += extra
                    live += extra
                del f
            frontier.reserve_at_least(live)
        key = _template_key(links,frame,hp,conductivity[i],I)
        hit = templates.get(key) if key is not None else None
        if hit is None:
            max_tri,excess = 1,0
            for idx in range(len(links)):
                f = links[idx][0]
                tri = len(f.tri)
                max_tri = max(max_tri,tri)
                if f.wall and f.j not in walls:
                    excess += 4096*max(0,tri-2)+512*max(0,len(f.ring)-4)
                del f
            if excess:
                wall_lease.resize(wall_lease.count+excess)
            frontier.reserve_at_least(live+(393216 if hp else 32768)*max_tri)
            with g.context(precision=BITS if hp else 53,round=g.RoundToNearest):
                if hp not in arms:
                    arms[hp] = _Basis(hp,cancel,I)
                K,m = arms[hp].build(links,frame,conductivity[i],walls)
            if templates and budget.available_bytes < K.nbytes:
                templates.clear()
                keys.resize(0)
            start = append(K)
            del K
            m.flags.writeable = False
            if key is not None and len(templates)<4096:
                # First seen wins. Include the table slot and (offset, mean) pair.
                cost = _key_bytes(key)+256
                if keys.count+cost <= 8<<20 and cost <= budget.available_bytes:
                    keys.resize(keys.count+cost)
                    templates[key] = (start,m)
        else:
            start,m = hit
            for j in cell[2]:
                faces[j].remaining -= 1
        end = cells.ids_ptr[i]+len(cell[2])
        cells.ids_ptr[i+1] = end
        cells.ids_data[cells.ids_ptr[i]:end] = cell[2]
        cells.m[i],cells.c[i],cells.lo[i],cells.hp[i],cells.k_off[i] = m,hi,lo,hp,start
        cells.mu[i] = S[[0,1,2,0,0,1],[0,1,2,1,2,2]]
        del key,links
        for j in cell[2]:
            if not faces[j].remaining:
                live -= faces[j]._live_bytes
                del faces[j]
                for arm in arms.values():
                    arm.faces.pop(j,None)
        frontier.trim(live)
    assert live == 0
    return walls


def build(geometry,conductivity,append,keys,budget,cancel,quad_live,wall_lease,cells):
    """Decode once. Adjacent owners share panels only at matching precision."""
    arms = {}
    try:
        return _build(geometry,conductivity,append,keys,budget,cancel,quad_live,wall_lease,cells,arms)
    finally:
        for arm in arms.values():
            arm.close()


def phi(x):
    return np.column_stack((x,x*x,x[:,0]*x[:,1],x[:,0]*x[:,2],x[:,1]*x[:,2]))


def derivative_null(f,h,V):
    if not V.size: return 0.
    # phi = x,y,z,xx,yy,zz,xy,xz,yz. Differentiate in dimensionless coordinates.
    if V.shape[1]==3:
        grad=V[None,:,:]
    else:
        H=np.zeros((len(V),3,3))
        for k in range(3): H[:,k,k]=2*V[:,3+k]
        for k,(i,j) in enumerate(((0,1),(0,2),(1,2)),6):
            H[:,i,j]=H[:,j,i]=V[:,k]
        grad=V[None,:,:3]+np.einsum('qj,nij->qni',f.y/h,H)
    N=f.normal
    tangent=grad-(grad*N).sum(-1,keepdims=True)*N
    return np.linalg.norm(tangent,axis=2).max()

def _stencil_bytes(k,cols,nq,k_det,same):
    # Namespace and array header allowance; D keeps its (nq,9) base.
    need = 1344+(56+8*cols)*k+72*nq
    if k_det is not None:
        # Vt and the detector's (k_det,9) design. A shared fit also shares A and support.
        need += 1280+8*cols*cols+(72 if same else 80+8*cols)*k_det
    return need


def _stencil(j,face,adj,centres,low,mu,first,last,cells,nfaces,frontier,base,admit):
    # Neighbour order is canonical. A detector may look one or more rings
    # further out but may never replace the chosen polynomial.
    seen,front = {j},{j}
    rings = []
    nq,live = len(face.y),0
    def fund(extra):
        # Admit each growth before it happens, over the arrays and sets already live.
        frontier.reserve_at_least(base+live+sys.getsizeof(seen)+sys.getsizeof(front)+extra)

    def design(ids):
        dc = (centres[ids]-centres[j])+(low[ids]-low[j])
        dist = np.linalg.norm(dc,axis=1)
        h = dist.max(initial=0.)
        if not h:
            return None
        X = phi(dc/h)
        X[:,3:] += (mu[ids]-mu[j])/(h*h)
        D = face.D/h
        D[:,3:] /= h
        return NS(ids=ids,h=h,X=X,D=D,w=1/np.sqrt(1+(dist/h)**2),fits={})

    def ring(depth):
        nonlocal front,live
        while front and len(rings)<depth:
            fund(512+32*len(front)+384*min(len(adj),sum(len(adj[k]) for k in front)))
            front = set().union(*(adj[k] for k in front))-seen
            fund(256+192*(len(seen)+len(front)))
            seen.update(front)
            if front:
                k = len(seen)-1
                fund(sys.getsizeof(seen)+4096+384*k+128*nq)
                rings.append(design(np.asarray(sorted(seen-{j}),int)))
                if rings[-1] is not None:
                    live += 1024+96*k+72*nq
        return rings[depth-1] if depth<=len(rings) else None

    def fit(r,cols):
        nonlocal live
        if cols not in r.fits:
            k = len(r.ids)
            fund(16384+40*cols*k+24*cols*cols)
            X = r.X[:,:cols]
            U,s,Vt = np.linalg.svd(r.w[:,None]*X,full_matrices=len(r.ids)<cols)
            rank = int(sum(s>RC*s[0]))
            A = (Vt[:rank].T/s[:rank])@(U[:,:rank].T*r.w)
            r.fits[cols] = NS(rank=rank,cond=s[0]/s[rank-1] if rank else math.inf,
                              N=Vt[rank:].T,A=A,X=X)
            live += 1024+8*cols*k+8*cols*cols
        return r.fits[cols]

    def candidate(r,cols,depth):
        b = fit(r,cols)
        fund(4096+64*len(r.ids)+768*nq)
        D = r.D[:,:cols]
        if b.cond>COND or np.max(abs(D@b.N),initial=0.)>NULL:
            return None
        if derivative_null(face,r.h,b.N.T)>NULL:
            return None
        if b.rank<cols and np.max(abs((face.project@D)[1:]@b.N),initial=0.)>NULL:
            return None
        G = b.A[:3]/r.h
        G = G-face.normal[:,None]*(face.normal@G)
        gain = np.linalg.norm(G,axis=0).sum()+np.linalg.norm(G.sum(1))
        return NS(r=r,b=b,cols=cols,D=D,gain=gain,depth=depth)

    def select(cols,start,limit):
        best = None
        for depth in range(start,limit+1):
            r = ring(depth)
            if r is None:
                # Coincident centres can gain span at the next physical depth.
                if depth>len(rings):
                    break
                continue
            v = candidate(r,cols,depth)
            if v is None:
                continue
            if v.gain*HALF<=1.5e-11:
                return v
            if best is None or v.gain<best.gain:
                best = v
        return best

    limit = 4
    v = select(9,1,limit)
    if v is None:
        limit = 6
        v = select(9,5,limit)
    augmented = False
    if v is None:
        limit = 4
        if face.role[0]=='cartesian':
            # A face has at most two owners, so its ends are the cells across it.
            donors = hop = {int(first[j])}
            for _ in range(2):
                total = top = 0
                for i in hop:
                    n = int(cells.ids_ptr[i+1]-cells.ids_ptr[i])
                    total,top = total+n,max(top,n)
                fund(sys.getsizeof(donors)+sys.getsizeof(hop)+4096
                     +512*min(len(cells)+1,2*total)+224*len(donors)+96*top)
                reached = set()
                for i in hop:
                    ids = cells.ids_view(i)
                    reached.update(first[ids].tolist(),last[ids].tolist())
                hop = reached-donors
                donors = donors|hop
            ids = next((r.ids for r in reversed(rings[:4]) if r is not None),())
            k = len(ids)+len(donors)
            fund(sys.getsizeof(donors)+sys.getsizeof(hop)+sys.getsizeof(reached)+4096
                 +96*len(donors)+384*k+128*nq)
            r = design(np.asarray([*ids,*(nfaces+i for i in sorted(donors))],int))
            del donors,hop,reached
            if r is None:
                return None
            live += 1024+96*k+72*nq
            v = candidate(r,9,min(4,len(rings)))
            if v is None or v.b.rank!=9 or v.gain*HALF>1.5e-11:
                return None
            augmented = True
        else:
            v = select(3,1,limit)
            if v is None:
                return None
    check,depth = v.r,v.depth
    while check is not None and len(check.ids)<=fit(check,v.cols).rank:
        depth += 1
        check = None if augmented or depth>limit else ring(depth)
    detector = fit(check,v.cols) if check is not None else None
    k = len(v.r.ids)
    # The retained charge is admitted while the scratch still covers the same arrays.
    admit(_stencil_bytes(k,v.cols,nq,None if detector is None else len(check.ids),check is v.r))
    fund(8*nq*k+48*k+1024)
    return NS(ids=v.r.ids, project=face.project@(v.D@v.b.A), D=v.D, A=v.b.A,
              detector=detector, support=None if check is None else check.ids,
              depth=v.depth,route='fcell2' if augmented else ('p2' if v.cols==9 else 'p1'))


def stencils(assembly,fixed,cancel,scratch,retained):
    """Fit one stencil per fixed wall; scratch stays charged until the caller closes it."""
    if not len(fixed):
        return {}
    nfaces,cells,walls = len(assembly.first),assembly.cells,assembly.walls
    frontier = _FrontierLease(scratch)
    # A dict of n integer keys, with its growth overlap.
    table = 512+128*len(fixed)
    live = 96*(nfaces+len(cells))+table
    frontier.reserve_at_least(live)
    c = np.empty((nfaces+len(cells),3))
    low,mu = np.empty_like(c),np.empty((len(c),6))
    vertices,adj = defaultdict(set),{}
    grown = live
    for j in fixed:
        j = int(j)
        f = walls[j]
        c[j],low[j],mu[j] = f.c,f.lo,f.mu
        grown += 512*len(f.ring)
        frontier.reserve_at_least(grown)
        adj[j] = None
        for v in f.ring:
            vertices[f.role,v].add(j)
    frontier.reserve_at_least(grown+288*len(adj)+192*sum(len(s)**2 for s in vertices.values()))
    for j in adj:
        f = walls[j]
        near = set()
        for v in f.ring:
            near.update(vertices[f.role,v])
        near.discard(j)
        adj[j] = near
        live += sys.getsizeof(near)
    del vertices,f,near
    frontier.trim(live)
    c[nfaces:],low[nfaces:],mu[nfaces:] = cells.c,cells.lo,cells.mu
    held = table
    lease = _FrontierLease(retained)
    lease.reserve_at_least(held)
    def admit(extra):
        nonlocal held
        held += extra
        lease.reserve_at_least(held)

    result = {}
    for j in adj:
        _check(cancel)
        result[j] = _stencil(j,walls[j],adj,c,low,mu,assembly.first,assembly.last,cells,nfaces,
                             frontier,live,admit)
        frontier.trim(live)
    retained.resize(held)
    return result


def _project(v,values,j,m):
    if v is None:
        return None
    diff = values[v.ids]-values[j]
    proj = v.project@diff
    if not abs(m@proj)<=1e-12:
        raise Refused(('mean projection',j))
    support = diff if v.support is None or v.support is v.ids else values[v.support]-values[j]
    lo,hi = min(0.,support.min()),max(0.,support.max())
    span = hi-lo
    if span>1e-12:
        if v.detector is None:
            trace = v.D@(v.A@diff)
            if max(trace.max()-hi,lo-trace.min())>.5*span:
                return None
        else:
            b = v.detector
            if abs(b.X@(b.A@support)-support).max()/span > (.05 if v.route=='fcell2' else .25):
                return None
    return proj[1:]


def wall_modes(prepared,wall,old,reference,cancel):
    """Lift scalar face means. Interior donors always use the pre-step stock."""
    values = np.concatenate((wall,old/prepared.cap))
    wdd = np.zeros((len(wall),6,2))
    routes = {}
    with g.context(precision=288):
        for j,v in prepared.stencils.items():
            _check(cancel)
            m = prepared.assembly.walls[j].m
            slopes = _project(v,values,j,m)
            routes[j] = 'mean' if slopes is None else v.route
            scalar = g.mpfr(float(wall[j]))-g.mpfr(float(reference))
            if slopes is not None:
                wdd[j,1:,0] = slopes
                scalar -= sum(g.mpfr(float(a))*g.mpfr(float(b)) for a,b in zip(m[1:],slopes,strict=True))
            scalar /= g.mpfr(float(m[0]))
            hi = float(scalar)
            wdd[j,0] = hi,float(scalar-hi)
    return wdd,routes
