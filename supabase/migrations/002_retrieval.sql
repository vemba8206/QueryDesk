-- Retrieval is server-side only. The service role must supply a verified user ID.
-- MATERIALIZED filtered sets force exact ranking within the authorized document scope.
create or replace function public.search_document_vectors(p_user_id uuid, p_document_ids uuid[], p_embedding extensions.vector(768), p_limit integer default 20)
returns table(chunk_id uuid, document_id uuid, filename text, content text, page_number integer, slide_number integer, section_title text, metadata jsonb, score double precision)
language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if p_limit < 1 or p_limit > 100 or coalesce(array_length(p_document_ids,1),0) = 0 then raise exception 'invalid search scope'; end if;
 return query
 with eligible as materialized (
   select c.id, c.document_id, d.original_filename, c.content, c.page_number, c.slide_number, c.section_title, c.metadata, c.embedding
   from public.document_chunks c join public.documents d on d.id=c.document_id
   where c.user_id=p_user_id and d.user_id=p_user_id and d.status='completed' and d.id=any(p_document_ids)
 )
 select e.id,e.document_id,e.original_filename,e.content,e.page_number,e.slide_number,e.section_title,e.metadata,
  (1 - (e.embedding <=> p_embedding))::double precision
 from eligible e order by e.embedding <=> p_embedding, e.id limit p_limit;
end $$;
revoke all on function public.search_document_vectors(uuid,uuid[],extensions.vector,integer) from public,anon,authenticated;
grant execute on function public.search_document_vectors(uuid,uuid[],extensions.vector,integer) to service_role;

create or replace function public.search_document_keywords(p_user_id uuid, p_document_ids uuid[], p_query text, p_limit integer default 20)
returns table(chunk_id uuid, document_id uuid, filename text, content text, page_number integer, slide_number integer, section_title text, metadata jsonb, score double precision)
language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if p_limit < 1 or p_limit > 100 or coalesce(array_length(p_document_ids,1),0) = 0 then raise exception 'invalid search scope'; end if;
 return query
 select c.id,c.document_id,d.original_filename,c.content,c.page_number,c.slide_number,c.section_title,c.metadata,
  ts_rank_cd(c.search_vector, websearch_to_tsquery('english', p_query))::double precision
 from public.document_chunks c join public.documents d on d.id=c.document_id
 where c.user_id=p_user_id and d.user_id=p_user_id and d.status='completed' and d.id=any(p_document_ids)
  and c.search_vector @@ websearch_to_tsquery('english', p_query)
 order by 9 desc,c.id limit p_limit;
end $$;
revoke all on function public.search_document_keywords(uuid,uuid[],text,integer) from public,anon,authenticated;
grant execute on function public.search_document_keywords(uuid,uuid[],text,integer) to service_role;

create index if not exists conversation_documents_document_idx on public.conversation_documents(document_id,conversation_id);

alter table public.messages add column if not exists client_request_id uuid;
alter table public.messages add column if not exists parent_message_id uuid references public.messages(id) on delete set null;
create unique index if not exists messages_user_request_key on public.messages(user_id,client_request_id) where client_request_id is not null;
create index if not exists messages_parent_idx on public.messages(parent_message_id,created_at);

alter table public.document_summaries add column if not exists source_references jsonb not null default '[]';
alter table public.document_summaries add column if not exists configuration_hash text not null default 'phase1';
alter table public.document_summaries drop constraint if exists document_summaries_document_id_summary_type_generation_model_key;
create unique index if not exists summary_cache_key on public.document_summaries(document_id,summary_type,generation_model,configuration_hash);

create or replace function public.set_conversation_documents(p_user_id uuid, p_conversation_id uuid, p_document_ids uuid[])
returns void language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 if not exists(select 1 from public.conversations where id=p_conversation_id and user_id=p_user_id) then raise exception 'conversation not found'; end if;
 if coalesce(array_length(p_document_ids,1),0)>20 then raise exception 'too many documents'; end if;
 if exists(select 1 from unnest(p_document_ids) x where not exists(select 1 from public.documents d where d.id=x and d.user_id=p_user_id and d.status='completed')) then raise exception 'unauthorized or incomplete document'; end if;
 delete from public.conversation_documents where conversation_id=p_conversation_id and user_id=p_user_id;
 insert into public.conversation_documents(conversation_id,document_id,user_id)
 select p_conversation_id,x,p_user_id from (select distinct unnest(p_document_ids) x) chosen;
end $$;
revoke all on function public.set_conversation_documents(uuid,uuid,uuid[]) from public,anon,authenticated;
grant execute on function public.set_conversation_documents(uuid,uuid,uuid[]) to service_role;
