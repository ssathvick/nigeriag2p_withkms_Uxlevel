"""Apply the scoped workflow to the supported native Registry and AWE sources."""
def once(source, old, new, count=1):
    if new in source:
        return source
    if source.count(old) != count:
        raise ValueError('Unsupported native service revision: '+old[:75])
    return source.replace(old,new)

def transform(key, source):
    role = "ROLES['Registry Household Submitter'] = 'proposer'\n\n"
    if key in ('registry_scope','awe_scope'):
        marker='def sign_registry_request' if key=='registry_scope' else 'def verified_identity'
        source=once(source,marker,role+marker)
    if key=='awe_scope':
        source=once(source,'async def can_create_registry(payload,identity,http_request):',
                    'async def can_create_registry(payload,identity,http_request,session):')
        source=once(source,"if not payload.artifact_type.startswith('registry.'):return True",
                    "if not payload.artifact_type.startswith('registry.'):\n        return (current.get() or {}).get('role') != 'proposer'")
        marker="    if payload.artifact_type!='registry.intake_form':return False"
        source=once(source,marker,'''    if payload.artifact_type == 'registry.change_request':
        context = payload.context or {}
        if (who.get('role') != 'proposer' or payload.requester != identity.subject
                or payload.policy_key != 'registry.change_request.household'
                or str(payload.artifact_id) != context.get('change_request_id')):
            return False
        return bool((await session.execute(text(
            'SELECT public.nsipa_awe_proposal_target(:household,:register)'
        ), {'household':context.get('household_id'), 'register':context.get('register_id')})).scalar())
'''+marker)
    if key=='awe_request':
        source=once(source,'can_create_registry(payload, identity, http_request)',
                    'can_create_registry(payload, identity, http_request, session)',2)
    if key=='integration':
        marker='        context = self._build_context(base, change_payload, policy.context_field_names)'
        source=once(source,marker,marker+'''
        from ..record_scope import actor
        if (actor.get() or {}).get('role') == 'proposer':
            context.update(change_request_id=str(change_request.change_request_id),
                           household_id=str(change_request.internal_record_id),
                           register_id=str(change_request.register_id))''')
    if key=='create':
        source=source.replace('row.model_dump(exclude_none=True) for row in (p.change_payload or [])',
                              'row.model_dump() for row in (p.change_payload or [])')
        marker='            register_definition: G2PRegisterDefinition = await self.validate_register_definition(change_request_request_payload.register_id, session)'
        source=once(source,marker,'''            from ..record_scope import actor
            from fastapi import HTTPException
            from sqlalchemy import text
            scoped = (actor.get() or {}).get('role') == 'proposer'
            proposal_id = None
            if scoped:
                p = change_request_request_payload
                items = [row.model_dump() for row in (p.change_payload or [])]
                row = items[0] if len(items) == 1 else {}
                rooms = row.get('rooms_count')
                assigned = await session.scalar(text('SELECT public.nsipa_proposal_target(:h,:r)'),
                                                {'h':p.internal_record_id, 'r':p.register_id})
                if (not assigned or not requester_sub or requester_sub != actor.get()['sub']
                        or p.section_register_id != p.register_id or p.section_id != 'hh_dwelling_services'
                        or p.tab_id != 'household_housing_services_tab' or p.documents
                        or set(row) != {'edit_action','internal_record_id','rooms_count'}
                        or row['edit_action'] != 'UPDATE' or row['internal_record_id'] != p.internal_record_id
                        or type(rooms) is not int or not 1 <= rooms <= 99):
                    raise HTTPException(403,'This assignment permits a Rooms proposal on the assigned household only.')
                # Stable across a lost reply between the two services. The native AWE
                # idempotency key uses this ID and the Registry transaction serializes retries.
                proposal_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'nsipa:household-proposal:'
                    + requester_sub + ':' + p.internal_record_id + ':' + str(rooms)))
                await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:id,0))'),
                                      {'id':proposal_id})
                existing = await session.get(G2PRegisterChangeRequest, proposal_id)
                if existing is not None:
                    return existing

'''+marker)
        marker='            returned = (await session.execute(select(G2PRegisterChangeRequest).where('
        source=once(source,marker,'''            if scoped:
                g2p_register_change_request.change_request_id = proposal_id
                g2p_register_change_request._payload.change_request_id = proposal_id
            returned = None if scoped else (await session.execute(select(G2PRegisterChangeRequest).where(''')
        marker="            if hasattr(g2p_register_change_request, '_payload'):"
        source=once(source,marker,'''            if scoped:
                await session.flush([g2p_register_change_request])
'''+marker)
        marker='            await session.commit()\n            await session.refresh(g2p_register_change_request)'
        source=once(source,marker,'''            if scoped and (not g2p_register_change_request.awe_request_id
                           or g2p_register_change_request.awe_request_status_summary not in ('pending-stage1','in_review-stage1')):
                raise HTTPException(503,'The independent review task could not be confirmed.')
'''+marker)
    compile(source, key+'.py','exec')
    return source
