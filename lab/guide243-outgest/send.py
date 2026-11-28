"""Seed a synthetic-only register, then use the installed Registry 1.2.1 outgestion path."""
import asyncio
import hashlib
import io
import json
import sys
import uuid
from datetime import datetime, timezone

from sqlalchemy import String, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session
from openg2p_registry_celery_worker.main import celery_app
from openg2p_registry_celery_worker.engine import Engine
from openg2p_fastapi_common.context import dbengine
from openg2p_registry_core.helpers import TemplateHelper, WebsubHelper, get_document_handler
from openg2p_registry_core.models import (
    DataModel, G2PRegistryDocument, G2PRegisterDefinition, OutgoingRawData,
    OutgoingTemplate, OutgoingTopic, OutgoingTransformedDataPayload,
)
from openg2p_registry_core.models.enum import DocumentBucket
from openg2p_registry_core.schemas import OutgoingTopicPayload, OutgoingTemplatePayload
from openg2p_registry_core.services.g2p_document_service import G2PDocumentService
from openg2p_registry_core.services.g2p_outgest_fanout_service import fanout_outgest_rows
from openg2p_registry_core.services.g2p_outgestion_configuration_service import G2POutgestionConfigurationService
from openg2p_registry_celery_worker.tasks.outgest_topic_register_worker import outgest_topic_register_worker
from openg2p_registry_celery_worker.tasks.outgest_data_transformation_worker import outgest_data_transformation_worker
from openg2p_registry_celery_worker.tasks.outgest_data_publish_worker import outgest_data_publish_worker

TOPIC='urn:openg2p:sandbox:km243:v1'
REGISTER='KM243_FIXTURE'
MODEL='KM243_EVENT_V1'
TEMPLATE=b'{"synthetic_reference":{{ expanded.internal_record_id | tojson }},"event_type":"registry.fixture.changed.v1"}'
class Base(DeclarativeBase):
    pass
class Fixture(Base):
    __tablename__='km243_synthetic_fixture'
    internal_record_id: Mapped[str]=mapped_column(String,primary_key=True)
    record_name: Mapped[str]=mapped_column(String)

engine=Engine.get_engine()
assert engine.url.host=='database' and engine.url.database=='registry243'
dbengine.set(Engine.get_async_engine())
helper=WebsubHelper()
assert helper.websub_base_url=='http://hub:8080'
storage=get_document_handler()
TemplateHelper()
G2PDocumentService()
def configuration():
    with engine.begin() as c:
        c.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
    G2PRegisterDefinition.metadata.create_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        if not s.get(G2PRegisterDefinition,REGISTER):
            s.add(G2PRegisterDefinition(register_id=REGISTER,register_mnemonic=REGISTER,register_purpose='REGISTER',outgest_applicable=True))
            s.add(DataModel(data_model_id=MODEL,data_model_mnemonic=MODEL,pattern_for_data_model='registry.fixture.changed.v1'))
        if not s.get(G2PRegistryDocument,MODEL):
            name=storage.upload(io.BytesIO(TEMPLATE),len(TEMPLATE),DocumentBucket.TEMPLATES,object_name='km243-v1.json.j2')
            s.add(G2PRegistryDocument(document_id=MODEL,document_store_id=name,bucket=DocumentBucket.TEMPLATES,source_filename='km243-v1.json.j2',created_by='sandbox-integration-lead'))
        s.commit()

async def configure():
    configuration()
    service=G2POutgestionConfigurationService()
    common={'register_id':REGISTER,'data_model_id':MODEL}
    with Session(engine) as s:
        topic=s.scalar(select(OutgoingTopic).filter_by(**common))
        template=s.scalar(select(OutgoingTemplate).filter_by(**common))
    if not template:
        await service.create_template(OutgoingTemplatePayload(**common,template_document_id=MODEL))
    if not topic:
        topic=await service.create_outgoing_topic(OutgoingTopicPayload(**common,websub_topic=TOPIC,description='Guide 243 isolated synthetic events'))
    assert topic.websub_topic==TOPIC and topic.is_active
    if topic.websub_register_status!='PROCESSED':
        outgest_topic_register_worker.run(topic.topic_id)
    print('Configured '+REGISTER+' / '+MODEL+' / '+TOPIC,flush=True)

async def deliver(ref):
    async with Engine.get_async_session_maker()() as session:
        result=await session.execute(select(OutgoingRawData).filter_by(change_request_id=ref))
        outgoing=result.scalar_one_or_none()
        if outgoing is None:
            record=Fixture(internal_record_id=ref,record_name='Synthetic delivery fixture')
            session.add(record)
            await session.flush()
            reg=await session.get(G2PRegisterDefinition,REGISTER)
            await fanout_outgest_rows(reg,record,session,changed_by='sandbox-integration-lead',changed_at=datetime.now(timezone.utc).replace(tzinfo=None),change_request_id=ref)
            await session.commit()
            outgoing=(await session.execute(select(OutgoingRawData).filter_by(change_request_id=ref))).scalar_one()
        out_id=outgoing.outgest_id
    process(out_id,ref)

def process(out_id,ref):
    with Session(engine) as s:
        out=s.get(OutgoingRawData,out_id)
        if out.transformation_status!='PROCESSED':
            outgest_data_transformation_worker.run(out_id)
        s.refresh(out)
        row=s.get(OutgoingTransformedDataPayload,out_id)
        assert row.transformed_data_json=={'synthetic_reference':ref,'event_type':'registry.fixture.changed.v1'}
        digest=hashlib.sha256(json.dumps(row.transformed_data_json).encode()).hexdigest()
        if out.publish_status!='PROCESSED':
            outgest_data_publish_worker.run(out_id)
        s.refresh(out)
        assert out.publish_status=='PROCESSED'
        print(json.dumps({'event':ref,'outgest':out_id,'sha256':digest,'status':out.publish_status,
            'transformation':out.transformation_status,'attempts':out.publish_number_of_attempts,
            'published_at':out.publish_datetime.isoformat()+'Z','topic':TOPIC,'template':MODEL,
            'register':REGISTER,'topic_id':out.topic_id}),flush=True)
async def main():
    try:
        if sys.argv[1]=='configure':
            await configure()
        elif sys.argv[1]=='receipt':
            ref=str(uuid.UUID(sys.argv[2]))
            with Session(engine) as s:
                row=s.scalars(select(OutgoingRawData).filter_by(change_request_id=ref)).one()
                body=s.get(OutgoingTransformedDataPayload,row.outgest_id).transformed_data_json
                assert body=={'event_type':'registry.fixture.changed.v1','synthetic_reference':ref}
                assert row.publish_status==row.transformation_status=='PROCESSED'
                print(json.dumps({'event':ref,'outgest':row.outgest_id,'status':row.publish_status,
                      'sha256':hashlib.sha256(json.dumps(body).encode()).hexdigest(),
                      'attempts':row.publish_number_of_attempts,'published_at':row.publish_datetime.isoformat()+'Z'}))
        else:
            await deliver(str(uuid.UUID(sys.argv[1])))
    finally:
        await Engine.get_async_engine().dispose()
asyncio.run(main())
