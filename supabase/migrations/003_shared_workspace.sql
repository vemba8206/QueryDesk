-- Converts prior user-owned rows into one shared workspace without deleting content.
-- Existing private rows become visible through the shared backend after this migration.
-- Review that disclosure before applying to a database with real user data.
do $$ declare t text; c record; begin
 foreach t in array array['documents','document_chunks','conversations','conversation_documents','messages','document_summaries','processing_jobs'] loop
  for c in select conname from pg_constraint where conrelid = ('public.' || t)::regclass and contype='f' and pg_get_constraintdef(oid) like '%auth.users%' loop
   execute format('alter table public.%I drop constraint %I', t, c.conname);
  end loop;
  execute format('alter table public.%I alter column user_id drop not null', t);
  execute format('revoke all on public.%I from public, anon, authenticated', t);
 end loop;
end $$;

drop policy if exists documents_owner on public.documents;
drop policy if exists chunks_owner on public.document_chunks;
drop policy if exists conversations_owner on public.conversations;
drop policy if exists conversation_documents_owner on public.conversation_documents;
drop policy if exists messages_owner on public.messages;
drop policy if exists summaries_owner on public.document_summaries;
drop policy if exists jobs_owner on public.processing_jobs;
drop policy if exists storage_owner_read on storage.objects;
alter table public.documents drop constraint if exists documents_status_check;
alter table public.documents add constraint documents_status_check check(status in ('pending','processing','completed','failed','deleting'));
alter table public.documents add column if not exists processing_stage text;
alter table public.documents add column if not exists storage_deleted boolean not null default false;
create unique index if not exists workspace_documents_hash on public.documents(content_hash) where user_id is null;
create unique index if not exists workspace_message_request_key on public.messages(client_request_id) where client_request_id is not null and user_id is null;

drop function if exists public.search_document_vectors(uuid,uuid[],extensions.vector,integer);
drop function if exists public.search_document_keywords(uuid,uuid[],text,integer);
drop function if exists public.set_conversation_documents(uuid,uuid,uuid[]);

create or replace function public.claim_processing_job(p_worker_id uuid, p_max_attempts integer default 3)
returns setof public.processing_jobs language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 update public.processing_jobs set status='failed', error_message='Processing lease expired after maximum attempts', lease_until=null, worker_id=null, updated_at=now()
 where status='processing' and lease_until<now() and attempt_count>=p_max_attempts;
 update public.documents d set status='failed',error_message='Processing lease expired after maximum attempts',updated_at=now()
 from public.processing_jobs j where j.document_id=d.id and j.status='failed' and d.status='processing';
 return query update public.processing_jobs j set status='processing', attempt_count=j.attempt_count+1,
  worker_id=p_worker_id, lease_until=now()+interval '1 hour', updated_at=now()
 where j.id=(select j2.id from public.processing_jobs j2 join public.documents d on d.id=j2.document_id
  where ((j2.status='pending' and j2.run_after<=now()) or (j2.status='processing' and j2.lease_until<now()))
  and j2.attempt_count<p_max_attempts and d.status<>'deleting'
  order by j2.run_after,j2.created_at for update of j2 skip locked limit 1)
 returning j.*;
end $$;

create or replace function public.complete_processing_job(p_job_id uuid,p_worker_id uuid,p_chunks jsonb,p_model text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare j public.processing_jobs%rowtype; c jsonb;
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 select * into j from public.processing_jobs where id=p_job_id and worker_id=p_worker_id and status='processing' and lease_until>now() for update;
 if not found then return false; end if;
 perform 1 from public.documents where id=j.document_id and status='processing' for update;
 if not found then return false; end if;
 delete from public.document_chunks where document_id=j.document_id;
 for c in select * from jsonb_array_elements(p_chunks) loop
  insert into public.document_chunks(document_id,user_id,chunk_index,content,embedding,token_count,page_number,slide_number,section_title,metadata)
  values(j.document_id,null,(c->>'chunk_index')::integer,c->>'content',(c->>'embedding')::extensions.vector,
   (c->>'token_count')::integer,(c->>'page_number')::integer,(c->>'slide_number')::integer,c->>'section_title',coalesce(c->'metadata','{}'::jsonb));
 end loop;
 update public.documents set status='completed',chunk_count=jsonb_array_length(p_chunks),embedding_model=p_model,processed_at=now(),updated_at=now(),error_message=null where id=j.document_id;
 update public.processing_jobs set status='completed',lease_until=null,worker_id=null,updated_at=now() where id=j.id;
 return true;
end $$;

create or replace function public.set_workspace_documents(p_conversation_id uuid,p_document_ids uuid[])
returns void language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if not exists(select 1 from public.conversations where id=p_conversation_id) then raise exception 'conversation not found'; end if;
 if coalesce(array_length(p_document_ids,1),0)>20 then raise exception 'too many documents'; end if;
 if exists(select 1 from unnest(p_document_ids) x where not exists(select 1 from public.documents d where d.id=x and d.status='completed')) then raise exception 'document is not ready'; end if;
 delete from public.conversation_documents where conversation_id=p_conversation_id;
 insert into public.conversation_documents(conversation_id,document_id,user_id)
 select p_conversation_id,x,null from (select distinct unnest(p_document_ids) x) chosen;
end $$;
revoke all on function public.set_workspace_documents(uuid,uuid[]) from public,anon,authenticated;
grant execute on function public.set_workspace_documents(uuid,uuid[]) to service_role;

create or replace function public.search_workspace_vectors(p_document_ids uuid[],p_embedding extensions.vector(768),p_model text,p_limit integer default 20)
returns table(chunk_id uuid,document_id uuid,filename text,content text,page_number integer,slide_number integer,section_title text,metadata jsonb,score double precision)
language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if p_limit<1 or p_limit>100 or coalesce(array_length(p_document_ids,1),0)=0 then raise exception 'invalid search scope'; end if;
 return query with eligible as materialized (
  select c.id,c.document_id,d.original_filename,c.content,c.page_number,c.slide_number,c.section_title,c.metadata,c.embedding
  from public.document_chunks c join public.documents d on d.id=c.document_id
  where d.status='completed' and d.embedding_model=p_model and d.id=any(p_document_ids))
 select e.id,e.document_id,e.original_filename,e.content,e.page_number,e.slide_number,e.section_title,e.metadata,
 (1-(e.embedding <=> p_embedding))::double precision from eligible e order by e.embedding <=> p_embedding,e.id limit p_limit;
end $$;
revoke all on function public.search_workspace_vectors(uuid[],extensions.vector,text,integer) from public,anon,authenticated;
grant execute on function public.search_workspace_vectors(uuid[],extensions.vector,text,integer) to service_role;

create or replace function public.search_workspace_keywords(p_document_ids uuid[],p_query text,p_model text,p_limit integer default 20)
returns table(chunk_id uuid,document_id uuid,filename text,content text,page_number integer,slide_number integer,section_title text,metadata jsonb,score double precision)
language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if p_limit<1 or p_limit>100 or coalesce(array_length(p_document_ids,1),0)=0 then raise exception 'invalid search scope'; end if;
 return query select c.id,c.document_id,d.original_filename,c.content,c.page_number,c.slide_number,c.section_title,c.metadata,
 ts_rank_cd(c.search_vector,websearch_to_tsquery('english',p_query))::double precision
 from public.document_chunks c join public.documents d on d.id=c.document_id
 where d.status='completed' and d.embedding_model=p_model and d.id=any(p_document_ids) and c.search_vector @@ websearch_to_tsquery('english',p_query)
 order by 9 desc,c.id limit p_limit;
end $$;
revoke all on function public.search_workspace_keywords(uuid[],text,text,integer) from public,anon,authenticated;
grant execute on function public.search_workspace_keywords(uuid[],text,text,integer) to service_role;
