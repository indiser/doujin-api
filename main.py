from fastapi import FastAPI, Request
import re
from datetime import datetime
import json
from curl_cffi.requests import AsyncSession
from contextlib import asynccontextmanager
import itertools
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from fastapi.responses import FileResponse

limiter = Limiter(key_func=get_remote_address)

session = AsyncSession(impersonate="chrome")

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await session.close()

app=FastAPI(lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

async def getManga(id: int):
    nhentai_url = f"https://nhentai.net/g/{id}/"
    config_api_url = "https://nhentai.net/api/v2/config"
    
    try:
        # 1. NO CUSTOM HEADERS. Let curl_cffi handle the fingerprinting automatically.
        response = await session.get(url=nhentai_url)
        
        # 2. PROPER ASYNC AWAIT for the configuration API
        config_response = await session.get(url=config_api_url)
        
        if response.status_code != 200:
            return {"Error": f"Failed to fetch page. Status: {response.status_code}"}

        # Handle CDN Configuration safely
        image_servers = ["https://i.nhentai.net"]
        thumb_servers = ["https://t.nhentai.net"]
        if config_response.status_code == 200:
            config_data = config_response.json()
            image_servers = config_data.get("image_servers", image_servers)
            thumb_servers = config_data.get("thumb_servers", thumb_servers)

        image_pool = itertools.cycle(image_servers)
        
        data_payload = {}
        json_pattern = r'<script type="application/json" data-sveltekit-fetched data-url="/api/v2/galleries/.*?">(.*?)</script>'
        match = re.search(json_pattern, response.text, re.DOTALL)
        
        # 3. STRICT VALIDATION. Do not proceed if the core payload is missing.
        if not match:
            return {"Error": "SvelteKit payload not found. WAF block or site structure changed."}

        raw_script_content = match.group(1)
        svelte_wrapper = json.loads(raw_script_content)
        gallery_data = json.loads(svelte_wrapper.get('body', '{}'))

        # Debug lines
        # print(re.findall(r'data-url="([^"]+)"', response.text))
        # print("related-container" in response.text)
        # print(list(gallery_data.keys()))
        # rel = gallery_data.get('related')
        # print(type(rel), len(rel) if rel else 0)
        # print(json.dumps(rel[:1] if isinstance(rel, list) else rel, indent=4))
        # print(repr(gallery_data.get('suggestions'))[:500])
        # print(repr(gallery_data.get('cover'))[:300])
        # print(repr(gallery_data.get('title'))[:300])

        media_id = gallery_data.get('media_id')
        pages = gallery_data.get('pages', [])
        page_urls = []

        for page in pages:
            path = page.get('path')
            if path:
                current_server = next(image_pool)
                page_urls.append(f"{current_server}/{path}")

        # 4. DEFENSIVE EXTRACTION. Prevent KeyErrors from crashing the server.
        tags = gallery_data.get('tags', [])
        data_payload = {
            'id': gallery_data.get('id'),
            'title': gallery_data.get('title', {}).get('english'),
            'date': datetime.fromtimestamp(gallery_data.get('upload_date', 0)).strftime('%Y-%m-%d') if gallery_data.get('upload_date') else None,
            'parodies': [tag.get('name') for tag in tags if tag.get('type') == 'parody'],
            'characters': [tag.get('name') for tag in tags if tag.get('type') == 'character'],
            'groups': [tag.get('name') for tag in tags if tag.get('type') == 'group'],
            'categories': [tag.get('name') for tag in tags if tag.get('type') == 'category'],
            'language': [tag.get('name') for tag in tags if tag.get('type') == 'language'],
            'favorites': gallery_data.get('num_favorites', 0),
            'tags': [tag.get('name') for tag in tags if tag.get('type') == 'tag'],
            'artists': [tag.get('name') for tag in tags if tag.get('type') == 'artist'],
            'num_pages': gallery_data.get('num_pages', 0),
            'media_id': media_id,
            'page_urls': page_urls
        }

        # 5. Extract the recommendations
        thumb_pool = itertools.cycle(thumb_servers)

        def build_rec(g):
            if not isinstance(g, dict):
                return None
            path = g.get('thumbnail')
            return {
                'id': g.get('id'),
                'title': g.get('english_title'),
                'japanese_title': g.get('japanese_title'),
                'num_pages': g.get('num_pages'),
                'favorites': g.get('num_favorites', 0),
                'thumbnail_image': f"{next(thumb_pool)}/{path}" if path else None,
            }

        def build_list(items):
            return [r for r in (build_rec(g) for g in (items or [])) if r]

        data_payload['recommendations'] = build_list(gallery_data.get('related'))


        # 6. Get the cover image
        cover = gallery_data.get('cover')
        cover_path = cover.get('path') if isinstance(cover, dict) else cover
        data_payload['cover_image'] = f"{next(thumb_pool)}/{cover_path}" if cover_path else None

        return data_payload
    
    except Exception as e:
        return {"Error": str(e)}

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse("favicon.ico")

@app.get("/")
@limiter.limit("3/second")
async def home(request: Request):
    return  {"Message":"Go To The EndPoint Moron /manga_id=id_number or /docs for swagger fastapi documentation"}


@app.get("/manga_id={manga_id}")
@limiter.limit("3/second")
async def getData(request: Request, manga_id:int):
    return await getManga(manga_id)
