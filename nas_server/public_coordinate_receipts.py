"""Offline binding of operator-qualified catalogue/ASTAP receipts to public JPEGs.

No network, database or solver calls. A changed/unqualified image stays
unpositioned; raw response/path/run metadata never enters the output records.
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urlparse, unquote_plus
import xml.etree.ElementTree as ET

from nas_server.public_images import identity, position, confirmed_image_position, publication_manifest
from nas_server.catalog_aliases import _CALDWELL_NGC, _MESSIER_NGC


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def indexed(rows):
    if not isinstance(rows,list):raise ValueError('receipt rows must be a list')
    result={}
    for row in rows:
        if not isinstance(row,dict):raise ValueError('receipt row must be an object')
        key=identity(row.get('target',''))
        if key in result:raise ValueError('ambiguous receipt identity')
        result[key]=row
    return result


def catalogue_position(row, target):
    """Verify one unambiguous recorded SIMBAD response, without resolving again."""
    if row.get('status')!='ok':raise ValueError('catalogue_lookup_unavailable')
    if row.get('declared_frame') not in ('ICRS','ICRS (Sesame jradeg/jdedeg, J2000 equinox)'):
        raise ValueError('catalogue_frame_unqualified')
    if any(not isinstance(row.get(k),str) for k in ('queried_at','lookup_name','query','response','response_sha256','resolver','oname')):
        raise ValueError('catalogue_lookup_unavailable')
    stamp=datetime.datetime.fromisoformat(row['queried_at'].replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('catalogue_time_unqualified')
    lookup=_CALDWELL_NGC.get(target) or _MESSIER_NGC.get(target) or target
    normalize=lambda s:' '.join(s.split()).casefold()
    if normalize(row['lookup_name'])!=normalize(lookup):raise ValueError('catalogue_alias_mismatch')
    query=urlparse(row['query'])
    if (query.scheme!='https' or query.hostname not in ('cds.unistra.fr','vizier.cfa.harvard.edu')
            or '/nph-sesame/' not in query.path or normalize(unquote_plus(query.query))!=normalize(lookup)):
        raise ValueError('catalogue_query_mismatch')
    raw=row['response']
    if hashlib.sha256(raw.encode('utf-8')).hexdigest()!=row['response_sha256']:
        raise ValueError('catalogue_response_hash_mismatch')
    if '<!DOCTYPE' in raw.upper() or '<!ENTITY' in raw.upper():raise ValueError('catalogue_xml_unsupported')
    root=ET.fromstring(raw);targets=root.findall('./Target');resolvers=root.findall('./Target/Resolver')
    if len(targets)!=1 or len(resolvers)!=1:raise ValueError('catalogue_response_ambiguous')
    if normalize(targets[0].findtext('name',''))!=normalize(lookup):raise ValueError('catalogue_response_name_mismatch')
    resolver=resolvers[0]
    if resolver.get('name')!=row['resolver'] or 'simbad' not in row['resolver'].lower():
        raise ValueError('catalogue_resolver_mismatch')
    if resolver.findtext('oname')!=row['oname']:raise ValueError('catalogue_object_mismatch')
    ra,dec=float(resolver.findtext('jradeg')),float(resolver.findtext('jdedeg'))
    if ra!=row['ra_deg'] or dec!=row['dec_deg']:raise ValueError('catalogue_position_mismatch')
    record={'target':target,'ra':ra,'dec':dec,'units':'deg','frame':'ICRS'}
    if position(record,target) is None:raise ValueError('catalogue_position_invalid')
    return record


def bind(items, astap_path, sesame_path, exported_root, library_root):
    """Return strict input records and a safe qualification receipt.

    The operator, not this binder, attests that ASTAP ran fresh on the pinned
    final. This checks that attestation's source/image/response consistency.
    """
    astap_path,sesame_path=Path(astap_path),Path(sesame_path)
    astap=json.loads(astap_path.read_text());sesame=json.loads(sesame_path.read_text())
    snapshot_hash=sha(astap_path)
    if sesame.get('snapshot_sha256')!=snapshot_hash:raise ValueError('ASTAP/catalogue snapshot binding mismatch')
    if 'require_fresh=True' not in astap.get('method',''):raise ValueError('fresh ASTAP attestation required')
    solves=indexed(astap.get('rows'));catalogue=indexed(sesame.get('rows'))
    exported_root,library_root=Path(exported_root).resolve(),Path(library_root).resolve()
    items=list(items)
    publication_manifest(items)  # duplicate identity/slug or unsafe public path refuses
    indexed(items)
    records=[];rows=[]
    for item in items:
        target=item['target'];key=identity(target);result={'target':target,'status':'unpositioned'}
        try:
            if key not in catalogue:raise ValueError('no_catalogue_receipt')
            record=catalogue_position(catalogue[key],target)
            if key not in solves:raise ValueError('no_astap_receipt')
            solve=solves[key]
            if solve.get('solve')!='ok':raise ValueError('astap_unsolved')
            if solve.get('astap_frame') not in ('ICRS','ICRS (ASTAP D20/Gaia) decimal degrees'):
                raise ValueError('astap_frame_unqualified')
            final,preview=Path(solve['final_fits']),Path(solve['preview_jpeg'])
            if (not final.resolve().is_relative_to(library_root) or not preview.resolve().is_relative_to(library_root)
                    or final.parent.resolve()!=preview.parent.resolve()):
                raise ValueError('source_scope_mismatch')
            if sha(final)!=solve['final_sha256']:raise ValueError('final_source_changed')
            if sha(preview)!=solve['preview_sha256']:raise ValueError('preview_source_changed')
            public=exported_root/item['img']
            if public.is_symlink() or not public.resolve().is_relative_to(exported_root):
                raise ValueError('public_image_scope_mismatch')
            public_hash=sha(public)
            from PIL import Image
            with Image.open(preview) as source:
                image=source.convert('RGB');image.thumbnail((1200,1200),Image.LANCZOS)
                buffer=io.BytesIO();image.save(buffer,format='JPEG',quality=88)
            if hashlib.sha256(buffer.getvalue()).hexdigest()!=public_hash:
                raise ValueError('public_image_not_bound_to_receipted_preview')
            # Recheck after re-encoding to refuse concurrently changed sources.
            if sha(preview)!=solve['preview_sha256'] or sha(final)!=solve['final_sha256']:
                raise ValueError('source_changed_during_binding')
            record['final_wcs']={'method':'ASTAP','fresh':True,'frame':'ICRS','units':'deg',
                'ra':solve['astap_centre_ra_deg'],'dec':solve['astap_centre_dec_deg'],'image_sha256':public_hash}
            if confirmed_image_position(record,target,public_hash) is None:
                raise ValueError('outside_identity_guard_or_invalid_centre')
            records.append(record)
            result.update(status='positioned',image_sha256=public_hash,
                final_source_sha256=solve['final_sha256'],preview_source_sha256=solve['preview_sha256'],
                response_sha256=catalogue[key]['response_sha256'])
        except (ValueError,KeyError,TypeError,OSError,ET.ParseError) as exc:
            # No private path or service response is copied to this receipt.
            reason=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            allowed={'catalogue_lookup_unavailable','catalogue_frame_unqualified','catalogue_time_unqualified',
                'catalogue_alias_mismatch','catalogue_query_mismatch','catalogue_response_hash_mismatch',
                'catalogue_xml_unsupported','catalogue_response_ambiguous','catalogue_response_name_mismatch',
                'catalogue_resolver_mismatch','catalogue_object_mismatch','catalogue_position_mismatch','catalogue_position_invalid',
                'no_catalogue_receipt','no_astap_receipt','astap_unsolved','astap_frame_unqualified',
                'source_scope_mismatch','final_source_changed','preview_source_changed','public_image_scope_mismatch',
                'public_image_not_bound_to_receipted_preview','source_changed_during_binding',
                'outside_identity_guard_or_invalid_centre'}
            result['reason']=reason if reason in allowed else 'receipt_or_source_unavailable'
        rows.append(result)
    report={'astap_snapshot_sha256':snapshot_hash,'catalogue_receipts_sha256':sha(sesame_path),
            'selected':len(items),'positioned':len(records),'unpositioned':len(items)-len(records),'rows':rows,
            'network':'not_used','solves':'not_run','database':'not_written',
            'scope':'offline receipt consistency and exact public-JPEG binding; not independent proof of solver execution'}
    return records,report
