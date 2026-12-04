import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import historical_research as hr

class ResearchTests(unittest.TestCase):
 def test_extracts_real_html_caches_and_checks_robots(self):
  class Response:
   def __init__(self,url,content,status=200,typ='text/html'):
    self.url=url; self.content=content.encode(); self.text=content; self.status_code=status;self.headers={'Content-Type':typ}
   def raise_for_status(self):
    if self.status_code>=400: raise RuntimeError('HTTP error')
  class Session:
   def __init__(self):self.urls=[]
   def get(self,url,**kw):
    self.urls.append(url)
    if url.endswith('/robots.txt'):return Response(url,'User-agent: *\nDisallow: /private\n',typ='text/plain')
    return Response(url,'<title>Archive</title><p>'+('historical evidence ' * 45)+'</p>')
  with tempfile.TemporaryDirectory() as d:
   session=Session();item={'url':'https://example.org/history','title':'Title','query':'history','provider':'test'}
   first=hr.retrieve_document(item,d,session=session); second=hr.retrieve_document(item,d,session=session)
   self.assertEqual(first,second);self.assertEqual(len(session.urls),2);self.assertEqual(first['url'],item['url']);self.assertTrue(first['text_sha256'])
   with self.assertRaises(PermissionError): hr.retrieve_document(dict(item,url='https://example.org/private'),d,session=session)
 def test_no_search_results_fails_closed(self):
  class Bad:
   def get(self,*a,**kw):raise hr.requests.ConnectionError('offline')
  with self.assertRaisesRegex(RuntimeError,'No accessible search'):hr.search_web(['test topic'],session=Bad())
 def test_inaccessible_sources_do_not_create_evidence(self):
  with tempfile.TemporaryDirectory() as d,patch.object(hr,'search_web',return_value=([{'url':'https://example.org/a'}],[])),patch.object(hr,'retrieve_document',side_effect=PermissionError('blocked')):
   with self.assertRaisesRegex(RuntimeError,'No accessible research documents'):hr.collect(['topic'],d)
 def test_transient_retrieval_error_has_bounded_retries(self):
  class Response:
   status_code=200;content=b'ok';headers={};url='https://example.org'
   def raise_for_status(self):pass
  class Session:
   def __init__(self):self.calls=0
   def get(self,*args,**kwargs):
    self.calls+=1
    if self.calls<3:raise hr.requests.ConnectionError('temporary')
    return Response()
  session=Session()
  with patch.object(hr.time,'sleep'):
   self.assertEqual(hr._get(session,'https://example.org').content,b'ok')
  self.assertEqual(session.calls,3)

 def test_institutional_sources_rank_before_more_relevant_general_pages(self):
  results=[{'url':'https://es.wikipedia.org/wiki/Tranvia','title':'Tranvía de Bogotá'},
           {'url':'https://revistas.javeriana.edu.co/articulo','title':'Tranvía y transporte urbano Bogotá'},
           {'url':'https://archive.example.org/tranvia','title':'Tranvía Bogotá'}]
  ranked=hr.rank_search_results(results,'tranvía Bogotá')
  self.assertEqual(ranked[0]['url'],results[1]['url'])
  self.assertEqual({item['url'] for item in ranked[1:]},{results[0]['url'],results[2]['url']})

 def test_rank_prefers_matching_period_over_later_urban_renewal(self):
  results=[{'url':'https://archive.edu.co/later','title':'Centro histórico Bogotá 1976-2000'},
           {'url':'https://example.org/period','title':'Bogotá 1880-1920 arquitectura'},
           {'url':'https://example.org/undated','title':'Centro histórico de Bogotá'}]
  self.assertEqual(hr.rank_search_results(results,'Cómo era el centro de Bogotá en 1920'),[results[1],results[2],results[0]])
  self.assertNotIn('como',hr._words('Cómo era Bogotá'))

 def test_spanish_sixties_are_expanded_for_period_ranking(self):
  self.assertEqual(hr.topic_years('la vida en los años 60 en Colombia'),{1960,1969})
  self.assertEqual(hr.topic_years('Colombia 1860'),{1860})
  self.assertEqual(hr.topic_years('Colombia'),set())

 def test_openalex_abstract_uses_retrieved_inverted_index_without_model_memory(self):
  work={'abstract_inverted_index':{'tram':[1],'The':[0],'opened':[2],'in':[3],'1884.':[4]}}
  self.assertEqual(hr._openalex_abstract(work),'The tram opened in 1884.')
  self.assertEqual(hr._openalex_abstract({'abstract_inverted_index':None}),'')

 def test_openalex_document_preserves_paper_and_api_provenance(self):
  abstract='Documented abstract evidence about the historical tram system in Bogotá. '*4
  index={}
  for i,word in enumerate(abstract.split()):index.setdefault(word,[]).append(i)
  class Response:
   def json(self):return {'abstract_inverted_index':index,'type':'article'}
  item={'url':'https://journal.example.edu/article','retrieval_url':'https://api.openalex.org/works/W1',
        'title':'Academic tram study','query':'tram Bogotá','provider':'openalex_oa'}
  with tempfile.TemporaryDirectory() as d,patch.object(hr,'allowed_by_robots',return_value=True),patch.object(hr,'_get',return_value=Response()):
   record=hr.retrieve_document(item,d)
  self.assertEqual(record['url'],item['url'])
  self.assertEqual(record['retrieval_url'],item['retrieval_url'])
  self.assertEqual(record['provider'],'openalex_oa')
  self.assertEqual(record['text'],abstract.strip())

 def test_public_html_is_optional_and_keeps_actual_retrieval_provenance(self):
  abstract='Documented abstract evidence about the historical tram system in Bogotá. '*4
  index={}
  for i,word in enumerate(abstract.split()): index.setdefault(word,[]).append(i)
  class API:
   def json(self): return {'abstract_inverted_index':index,'type':'article','publication_date':'2020-01-01'}
  class HTML:
   headers={'Content-Type':'text/html'}; url='https://journal.example.edu/full'
   text='<title>Historical tram</title><p>'+('Historical tram Bogotá primary documentary text. '*30)+'</p>'
  item={'url':'https://journal.example.edu/article','retrieval_url':'https://api.openalex.org/works/W1',
        'title':'Historical tram Bogotá','query':'tram Bogotá','provider':'openalex_oa'}
  with tempfile.TemporaryDirectory() as d,patch.object(hr,'allowed_by_robots',return_value=True),patch.object(hr,'_get',side_effect=[API(),HTML()]):
   record=hr.retrieve_document(item,d,include_full_html=True)
  self.assertEqual(record['full_text_url'],HTML.url); self.assertEqual(record['content_kind'],'public_html')
  self.assertEqual(record['publication_date'],'2020-01-01')

 def test_source_policy_accepts_official_education_and_academic_records_only(self):
  self.assertEqual(hr.source_category({'url':'https://archivobogota.gov.co/a'}),'colombian_official')
  self.assertEqual(hr.source_category({'url':'https://universidad.edu.co/a'}),'educational_institution')
  self.assertEqual(hr.source_category({'url':'https://doi.org/10.123/a','provider':'openalex_oa','work_type':'article'}),'academic_openalex')
  self.assertIsNone(hr.source_category({'url':'https://example.org/a','provider':'openalex_oa','work_type':'dataset'}))
  self.assertIsNone(hr.source_category({'url':'https://es.wikipedia.org/wiki/Bogota'}))

 def test_journalistic_sources_and_publication_date_are_labeled(self):
  self.assertEqual(hr.source_category({'url':'https://www.eltiempo.com/historia'}),'colombian_journalism')
  parser=hr.ParagraphExtractor()
  parser.feed('<meta property="article:published_time" content="2024-12-07"><p>La historia local.</p>')
  self.assertEqual(parser.publication_date,'2024-12-07')
  self.assertNotIn('2024-12-07',' '.join(parser.text))

 def test_requested_geography_prioritizes_matching_titles(self):
  items=[{'url':'https://a.edu.co/medellin','title':'Vida cotidiana Medellín 1920'},
         {'url':'https://a.edu.co/bogota','title':'Vida cotidiana Bogotá 1920'}]
  def doc(item,*args,**kwargs):
   return {'url':item['url'],'title':item['title'],'text':'Bogotá vida cotidiana 1920 y ciudad','text_sha256':item['url']}
  with tempfile.TemporaryDirectory() as d, patch.object(hr,'search_web',return_value=(items,[])),patch.object(hr,'retrieve_document',side_effect=doc):
   found,_=hr.collect(['vida cotidiana'],d,max_sources=1,topic='vida cotidiana Bogotá 1920',scope_geography='Bogotá')
  self.assertEqual(found[0]['url'],'https://a.edu.co/bogota')

 def test_collect_rejects_unsupported_source_before_retrieval(self):
  item={'url':'https://example.org/blog','title':'Bogota historia'}
  with tempfile.TemporaryDirectory() as d, patch.object(hr,'search_web',return_value=([item],[])), patch.object(hr,'retrieve_document') as retrieve:
   with self.assertRaisesRegex(RuntimeError,'No accessible research documents'):
    hr.collect(['Bogota'],d)
   retrieve.assert_not_called()

 def test_decade_topic_filters_unrelated_country_and_period(self):
  items=[{'url':'https://a.edu.co/'+s,'title':s} for s in ('chile','old','relevant')]
  docs={
   'chile':{'url':items[0]['url'],'title':'Vida en Chile 1960','text':'vida cotidiana de Chile','text_sha256':'1'},
   'old':{'url':items[1]['url'],'title':'Vida en Colombia 1930','text':'vida cotidiana de Colombia','text_sha256':'2'},
   'relevant':{'url':items[2]['url'],'title':'Vida en Colombia 1960','text':'vida cotidiana de Colombia','text_sha256':'3'}}
  with tempfile.TemporaryDirectory() as d, patch.object(hr,'search_web',return_value=(items,[])), patch.object(hr,'retrieve_document',side_effect=lambda item,*a,**kw:docs[item['title']]):
   found,errors=hr.collect(['vida cotidiana'],d,topic='vida en Colombia en los años 60')
  self.assertEqual([d['text_sha256'] for d in found],['3'])
  self.assertEqual(len(errors),2)

 def test_cultural_topic_filler_does_not_hide_key_term(self):
  words=hr._words('Asi celebrabamos el dia de las velitas antiguamente')
  self.assertEqual(words,{'velitas'})

 def test_local_leads_are_discovery_only_and_policy_checked(self):
  item={'url':'https://www.museocolonial.gov.co/example','title':'velitas historia', 'query':'velitas','provider':'institutional_directory'}
  document={'url':item['url'],'title':'velitas','text':'velitas tradition', 'text_sha256':'hash'}
  with tempfile.TemporaryDirectory() as d, patch.object(hr,'search_web',return_value=([item],[])), patch.object(hr,'retrieve_document',return_value=document) as retrieve:
   found,_=hr.collect(['velitas'],d,topic='Asi celebrabamos las velitas antiguamente')
  retrieve.assert_called_once();self.assertEqual(found[0]['source_category'],'colombian_official')

 def test_local_directory_discovers_only_matching_topics_and_cache_version(self):
  with tempfile.TemporaryDirectory() as d, patch.object(hr,'search_openalex',return_value=[]), patch.object(hr,'_get',side_effect=hr.requests.ConnectionError('offline')):
   found,_=hr.search_web(['velitas'],cache_dir=d,topic='velitas')
  self.assertTrue(any(item['provider']=='institutional_directory' for item in found))
  self.assertTrue(all(hr.source_category(item) for item in found))
