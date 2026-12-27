"""Polynomials between edges, and implicit steps in time: what the solutions beside a contact are made of (#138)."""
from functools import cached_property
import math

import numpy as np
from numpy.polynomial import legendre
from scipy.linalg import eigh

from .contact_layer import DIFFUSED

_ROOT = math.sqrt(6)
STAGES = np.array([(4-_ROOT)/10, (4+_ROOT)/10, 1.])                                # of a step, after its start
RATE = np.linalg.inv([[(88-7*_ROOT)/360, (296-169*_ROOT)/1800, (-2+3*_ROOT)/225],
                       [(296+169*_ROOT)/1800, (88+7*_ROOT)/360, (-2-3*_ROOT)/225],
                       [(16-_ROOT)/36, (16+_ROOT)/36, 1/9]])
FIT = np.linalg.inv(np.vander([0., *STAGES], increasing=True))


class Axis:
    """Polynomials between edges that share their end values, held by their values at Lobatto's points."""

    def __init__(self, edges, degree):
        self.edges, self.half = np.array(edges), np.diff(edges)/2
        self.count, top = len(self.half), [0]*degree+[1]
        z = np.concatenate([[-1.], np.sort(legendre.legroots(legendre.legder(top)).real), [1.]])
        self.fit = np.linalg.inv(legendre.legvander(z, degree))
        self.climb = np.array([[2.*k+1 if k < j and (j-k) % 2 else 0. for j in range(degree+1)] for k in range(degree+1)])
        self.slope, self.scale = legendre.legvander(z, degree)@self.climb@self.fit, 1/self.half
        self.index = np.arange(self.count)[:, None]*degree+np.arange(degree+1)
        self.own = (self.edges[:-1]+self.half)[:, None]+self.half[:, None]*z           # those on an edge once a side
        self.weight = self.half[:, None]*2/(degree*(degree+1)*legendre.legval(z, top)**2)
        self.x = np.zeros(self.count*degree+1)
        self.x[self.index] = self.own
        self.mass, self.stiff = np.zeros(len(self.x)), np.zeros((len(self.x),)*2)
        for index, weight, scale in zip(self.index, self.weight, self.scale, strict=True):
            self.mass[index] += weight
            self.stiff[np.ix_(index, index)] += (self.slope.T*weight)@self.slope*scale**2

    @cached_property
    def spectrum(self):
        """How fast each mode fades by conduction alone, and the modes at the nodes."""
        return eigh(float(DIFFUSED)*self.stiff, np.diag(self.mass))

    def at(self, place):
        return int(np.argmin(np.abs(self.x-place)))

    def rows(self, x, below=False):
        """The element of each place, and what turns its values at the nodes into the value and the slope there. An edge
        belongs to the element above it, or the one ``below``."""
        k = np.clip(np.searchsorted(self.edges, x, side='right')-1-below, 0, self.count-1)
        base = legendre.legvander((x-self.edges[k])*self.scale[k]-1, len(self.climb)-1)
        return k, np.array([base@self.fit, base@self.climb@self.fit*self.scale[k][:, None]])

    def dense(self, x, order=0):
        k, rows = self.rows(np.atleast_1d(np.asarray(x, float)))
        out = np.zeros((len(k), len(self.x)))
        np.put_along_axis(out, self.index[k], rows[order], 1)
        return out

    def points(self, low, high):
        """Places and weights that add up polynomials from one place to another."""
        z, w = legendre.leggauss(len(self.climb))
        ends = np.unique(np.clip(self.edges, low, high))
        half = np.diff(ends)/2
        return ((ends[:-1]+half)[:, None]+half[:, None]*z).ravel(), (half[:, None]*w).ravel()
