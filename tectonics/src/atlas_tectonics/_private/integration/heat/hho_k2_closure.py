"""Signed polygon quadrature, local HHO reconstruction and scalar wall traces.

The cell space is P2, the reconstruction is P3 and each face has six P2
coefficients. All offsets are formed before converting to floating point.
"""
from collections import defaultdict
from itertools import combinations_with_replacement
import math
from struct import pack
import sys
from types import SimpleNamespace as NS

import gmpy2 as g
import numpy as np
from scipy.special import roots_legendre

from . import functionals_kernel as F, mpfr_lu
from .low_geometry_kernel import _check

BITS = 160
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
parents = []
for e in powers[4:]:
    v = list(e)
    k = next(k for k,n in enumerate(v) if n)
    v[k] -= 1
    parents.append((powers.index(tuple(v)),k))


def values(X,n):
    t = np.empty((len(X),n),X.dtype)
    t[:,0] = 1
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


def _face(raw, j, linked):
    if not raw.get('vertices_m') or len(raw.get('owners', ())) != len(linked):
        raise Refused(('polygon and owners required',j))
    a, centre = _point(raw['area_vector_m2']), _point(raw['centroid_m'])
    k = max(range(3),key=lambda axis:abs(a[axis]))
    if not a[k]:
        raise Refused(('zero face area',j))
    ring = tuple(map(_point,raw['vertices_m']))
    C = np.array([[F.mq(q) for q in row] for row in F.face_second_moment(raw)],object)
    i,b = sorted((axis for axis in range(3) if axis!=k),key=lambda axis:-C[axis,axis])
    if C[i,i]<=0:
        raise Refused(('singular face chart',j))
    ratio = C[i,b]/C[i,i]
    # face_second_moment already checked the signed sum against +/- a.
    offset = [F.sub(t,centre) for t in ring]
    root = offset[0]
    pieces = [((root,y,z),F.cross(F.sub(y,root),F.sub(z,root))[k]/(2*a[k]))
              for y,z in zip(offset[1:-1],offset[2:],strict=True)]
    orient = 1 if sum(q for _,q in pieces)>0 else -1
    return NS(j=j, a=a, p=centre, C=C, chart=(i,b,k,ratio,C[i,i],C[b,b]-ratio*C[i,b]),
              tri=[(tri,q*orient) for tri,q in pieces if q], ring=ring,
              role=(raw.get('geometry_kind','unspecified'),raw.get('boundary_role','unspecified')),
              kind=raw.get('kind'), wall=len(linked)==1)


def _cell(cell, faces):
    volume, _, ids, signs = cell[:4]
    volume = F.mq(volume)
    links = [(faces[j],sign) for j,sign in zip(ids,signs,strict=True)]
    # The stored metric point can differ from the volume centroid.
    weights = [sign*F.dot(f.a,f.p) for f,sign in links]
    centre = tuple(sum(w*f.p[d] for w,(f,_) in zip(weights,links,strict=True))/(4*volume)
                   for d in range(3))
    covariance = np.zeros((3,3),object)
    cones = []
    for f,sign in links:
        off = F.sub(f.p,centre)
        cone = sign*F.dot(f.a,off)
        if cone<=0:
            raise Refused(('nonpositive star height',f.j))
        covariance += (f.C+np.outer(off,off))*cone
        cones.append((f,sign,off,cone))
    S = np.array(covariance/(5*volume),float)
    vals,U = np.linalg.eigh(S)
    if not (vals>0).all():
        raise Refused('nonpositive covariance')
    return centre, S, cones, (U/np.sqrt(vals)).T, vals[-1]/vals[0] >= 1e7


class _Basis:
    def __init__(self,hp,cancel):
        self.dtype = object if hp else float
        self.cast = g.mpfr if hp else float
        self.sqrt = g.sqrt if hp else math.sqrt
        self.cancel = cancel
        self.faces = {}
        self.grad = grad.astype(self.dtype)
        self.hess = hess.reshape(9,-1).astype(self.dtype)
        s,w = _rule(hp)
        self.radial = np.array([w@(s**(d+2)) for d in range(6)])[list(map(sum,powers))]
        u,v = np.repeat(s,4),np.tile(s,4)
        self.bary = np.column_stack((1-u,u*(1-v),u*v))
        self.w = 2*u*np.outer(w,w).ravel()

    def arr(self,x):
        return np.array([self.cast(t) for t in x],dtype=self.dtype)

    def solve(self,A,B):
        if self.dtype is float:
            return np.linalg.solve(A,B)
        lu = mpfr_lu.factor([list(enumerate(row)) for row in A],precision=BITS,cancel=self.cancel)
        return np.array([mpfr_lu.solve(lu,col,cancel=self.cancel) for col in B.T],object).T

    def quadrature(self,f):
        if f.j in self.faces:
            return self.faces.pop(f.j)
        i,j,k,r,c0,c1 = f.chart
        c0,c1 = self.cast(c0),self.cast(c1)
        square = self.cast(F.dot(f.a,f.a))
        if min(c0,c1,square)<=0:
            raise Refused(('degenerate panel',f.j))
        r0,r1 = self.sqrt(c0),self.sqrt(c1)
        A = self.sqrt(square)
        y,uv,w = [],[],[]
        for tri,frac in f.tri:
            y.append(self.bary@np.array([self.arr(t) for t in tri]))
            uv.append(self.bary@np.array([[self.cast(t[i])/r0,self.cast(t[j]-r*t[i])/r1] for t in tri]))
            w.append(self.w*self.cast(frac))
        y,w = np.vstack(y),np.concatenate(w)
        u,v = np.vstack(uv).T
        chi = np.column_stack((np.ones(len(u),int),u,v,u*u,u*v,v*v))
        W = chi.T*w
        M = W@chi
        p = NS(A=A, n=self.arr(f.a)/A, w=w, y=y, M=M, W=W, project=self.solve(M,W))
        if not f.wall and f.remaining:
            self.faces[f.j] = p
        return p

    def build(self,links,frame,kappa,walls):
        B = np.array([self.arr(row) for row in frame])
        metric = B@B.T
        nf = len(links)
        nl = 10+6*nf
        rhs = np.zeros((19,nl), self.dtype)
        moments = np.zeros(len(powers),self.dtype)
        tabs = []
        for pos,(f,s,off,cone) in enumerate(links):
            _check(self.cancel)
            f.remaining -= 1
            p = self.quadrature(f)
            if f.wall:
                walls[f.j] = _wall(f,p)
            x = (p.y+self.arr(off))@B.T
            mon = values(x,len(powers))
            weight = self.cast(cone)
            moments += (p.w@mon)*weight
            T = p.project@mon[:,:20]
            normal = (B@p.n)*s
            dn = (normal@self.grad.reshape(3,-1)).reshape(10,19)
            sl = slice(10+6*pos,16+6*pos)
            rhs[:,sl] = (dn.T@(mon[:,:10].T@p.W.T))*p.A
            tabs.append((p,sl,T,weight/p.A))
        moments *= self.radial
        cross = moments[gram]
        M = cross[:,:10]
        m0 = M[:,0]/M[0,0]
        Cc = self.solve(M,cross[:,10:])
        # Each D_a maps a P3 coefficient vector to its P2 derivative.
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
            r = slice(6*pos,6*pos+6)
            D[r,:10] = T[:,:10]
            D[r,10:] = T[:,10:]-T[:,:10]@Cc
            W = p.M*(p.A/d)
            WD[r] = W@D[r]
            diag.append((sl,W))
        # Block form keeps the identity out of dense object products.
        def times_P(X):
            Y = X[:,10:]@R[9:]
            Y[:,:10] += X[:,:10]
            return Y
        H = times_P(D.T@WD)
        H[:,10:] -= WD.T
        GR = G@R
        GR[9:] += H[10:]
        K = R.T@GR
        K[:10] += H[:10]
        K[10:] -= times_P(WD)
        for sl,W in diag:
            K[sl,sl] += W
        K *= self.cast(kappa)
        return K.astype(float,copy=False), np.asarray(m0,float)


def _wall(f,p):
    y,w = p.y.astype(float),p.w.astype(float)
    P = phi(y)
    mu = (w@P)/w.sum()
    c,lo = _split(f.p)
    return NS(c=c, lo=lo, mu=mu[3:], y=y, D=P-mu, normal=p.n.astype(float),
              project=p.project.astype(float), m=np.asarray(p.M[0]/p.M[0,0],float),
              role=f.role, ring=f.ring)


def _template_key(links,frame,hp,kappa):
    """Exact ordered local inputs. Only translations can drop out of the key."""
    if len(links)!=6 or any(f.wall for f, *_ in links):
        return None
    return (bool(hp),pack('<d',kappa),frame.tobytes(),
            tuple((sign,f.a,tuple(f.C.flat),f.chart,tuple(f.tri),off,cone)
                  for f,sign,off,cone in links))


def _key_bytes(value):
    # Count the exact rationals too. A key can outlive its decoded faces.
    size = sys.getsizeof(value)
    if type(value) is tuple:
        size += sum(map(_key_bytes,value))
    return size


def build(geometry,conductivity,append,keys,budget,cancel):
    """Decode once. Adjacent owners share panels only at matching precision."""
    view = getattr(geometry,'_indexed',None)
    record = None if view is not None else geometry.record()
    faces = {}
    cells, walls, neighbours = [], {}, [set() for _ in geometry._cells]
    arms = {}
    templates = {}
    for i,cell in enumerate(geometry._cells):
        _check(cancel)
        for j in cell[2]:
            if j in faces:
                continue
            linked = geometry._incidence[j]
            if view is None:
                raw = record['faces'][j]
            else:
                owned = view.face(j)
                raw = owned.value
            f = faces[j] = _face(raw,j,linked)
            if view is not None:
                del owned,raw
            f.remaining = len(linked)
            if len(linked)==2:
                a,b = linked[0][0],linked[1][0]
                neighbours[a].add(b)
                neighbours[b].add(a)
        centre,S,links,frame,hp = _cell(cell,faces)
        key = _template_key(links,frame,hp,conductivity[i])
        hit = templates.get(key) if key is not None else None
        if hit is None:
            with g.context(precision=BITS if hp else 53):
                if hp not in arms:
                    arms[hp] = _Basis(hp,cancel)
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
            for f, *_ in links:
                f.remaining -= 1
        hi,lo = _split(centre)
        cells.append(NS(ids=np.asarray(cell[2],np.int32),m=m,c=hi,lo=lo,
                        mu=S[[0,1,2,0,0,1],[0,1,2,1,2,2]],hp=hp,K=start))
        for j in cell[2]:
            if not faces[j].remaining:
                del faces[j]
                for arm in arms.values():
                    arm.faces.pop(j,None)
        del key,links
    return cells,walls,neighbours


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

def _stencil(j,face,adj,centres,low,mu,first,neighbours,nfaces):
    # Neighbour order is canonical. A detector may look one or more rings
    # further out but may never replace the chosen polynomial.
    seen,front = {j},{j}
    rings = []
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
        nonlocal front
        while front and len(rings)<depth:
            front = set().union(*(adj[k] for k in front))-seen
            seen.update(front)
            if front:
                rings.append(design(np.asarray(sorted(seen-{j}),int)))
        return rings[depth-1] if depth<=len(rings) else None

    def fit(r,cols):
        if cols not in r.fits:
            X = r.X[:,:cols]
            U,s,Vt = np.linalg.svd(r.w[:,None]*X,full_matrices=len(r.ids)<cols)
            rank = int(sum(s>RC*s[0]))
            A = (Vt[:rank].T/s[:rank])@(U[:,:rank].T*r.w)
            r.fits[cols] = NS(rank=rank,cond=s[0]/s[rank-1] if rank else math.inf,
                              N=Vt[rank:].T,A=A,X=X)
        return r.fits[cols]

    def candidate(r,cols,depth):
        b = fit(r,cols)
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
            donors = {first[j]}
            for _ in range(2):
                donors.update(set().union(*(neighbours[i] for i in donors)))
            ids = next((r.ids for r in reversed(rings[:4]) if r is not None),())
            r = design(np.asarray([*ids,*(nfaces+i for i in sorted(donors))],int))
            if r is None:
                return None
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
    return NS(ids=v.r.ids, project=face.project@(v.D@v.b.A), D=v.D, A=v.b.A,
              detector=detector, support=None if check is None else check.ids,
              depth=v.depth,route='fcell2' if augmented else ('p2' if v.cols==9 else 'p1'))


def stencils(assembly,fixed,cancel):
    if not len(fixed):
        return {}
    nfaces = len(assembly.first)
    c = np.empty((nfaces+len(assembly.cells),3))
    low,mu = np.empty_like(c),np.empty((len(c),6))
    vertices = defaultdict(set)
    for j in fixed:
        f = assembly.walls[j]
        c[j],low[j],mu[j] = f.c,f.lo,f.mu
        for v in f.ring:
            vertices[f.role,v].add(j)
    adj = {j:set().union(*(vertices[assembly.walls[j].role,v] for v in assembly.walls[j].ring))-{j}
           for j in fixed}
    for i,b in enumerate(assembly.cells,nfaces):
        c[i],low[i],mu[i] = b.c,b.lo,b.mu
    result = {}
    for j in fixed:
        _check(cancel)
        result[j] = _stencil(j,assembly.walls[j],adj,c,low,mu,assembly.first,assembly.neighbours,nfaces)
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
