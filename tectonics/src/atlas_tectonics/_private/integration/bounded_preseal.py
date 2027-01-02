"""The saved record identities of a head, for the run record."""


def record_identities(head):
    refs = dict(head['exterior_state']['record_blobs'], **head['exterior_advance']['record_blobs'],
                certification=head['differential_certification']['record_blob'],
                differential=head['differential_geometry']['record_blob'])
    result = {name: {'sha256': ref['sha256'], 'nbytes': ref['bytes']} for name, ref in refs.items()}
    for name, wire in (('partition', head['differential_partition']['compact_partition']),
                       ('mesh', head['exterior_state']['compact_mesh']['segment'])):
        identity = wire['identity']
        result[name] = {'sha256': identity['sha256'], 'nbytes': identity['canonical_bytes']}
    return result
