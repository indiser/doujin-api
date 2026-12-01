from fastapi import FastAPI, Request
from datetime import datetime
import json
import re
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

app = FastAPI(lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

async def getManga(id: int):
    gallery_api_url = f"https://nhentai.net/api/v2/galleries/{id}?include=related"
    nhentai_url = f"https://nhentai.net/g/{id}/"
    config_api_url = "https://nhentai.net/api/v2/config"

    try:
        config_response = await session.get(url=config_api_url)
        image_servers = ["https://i.nhentai.net"]
        thumb_servers = ["https://t.nhentai.net"]
        if config_response.status_code == 200:
            config_data = config_response.json()
            image_servers = [s.rstrip("/") for s in (config_data.get("image_servers") or image_servers)]
            thumb_servers = [s.rstrip("/") for s in (config_data.get("thumb_servers") or thumb_servers)]

        image_pool = itertools.cycle(image_servers)
        thumb_pool = itertools.cycle(thumb_servers)

        gallery_data = None
        api_response = await session.get(url=gallery_api_url)
        if api_response.status_code == 200:
            gallery_data = api_response.json()
        else:
            response = await session.get(url=nhentai_url)
            if response.status_code != 200:
                return {"Error": f"Failed to fetch page. Status: {response.status_code}"}

            json_pattern = r'<script type="application/json" data-sveltekit-fetched data-url="/api/v2/galleries/.*?">(.*?)</script>'
            match = re.search(json_pattern, response.text, re.DOTALL)
            if not match:
                return {"Error": "SvelteKit payload not found. WAF block or site structure changed."}

            svelte_wrapper = json.loads(match.group(1))
            gallery_data = json.loads(svelte_wrapper.get('body', '{}'))

        media_id = gallery_data.get('media_id')
        pages = gallery_data.get('pages', [])
        page_urls = []

        for page in pages:
            path = page.get('path')
            if path:
                current_server = next(image_pool)
                page_urls.append(f"{current_server}/{path.lstrip('/')}")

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

        recommendations = []
        for item in gallery_data.get('related', []):
            rec_id = item.get('id')
            if rec_id is None:
                continue

            rec_title = item.get('english_title') or item.get('japanese_title') or "Unknown Title"
            thumb_path = item.get('thumbnail')
            thumbnail_url = f"{next(thumb_pool)}/{thumb_path.lstrip('/')}" if thumb_path else None

            recommendations.append({
                'id': int(rec_id),
                'title': rec_title,
                'thumbnail_image': thumbnail_url
            })

        data_payload['recommendations'] = recommendations

        cover_path = gallery_data.get('cover', {}).get('path')
        if cover_path:
            data_payload['cover_image'] = f"{next(thumb_pool)}/{cover_path.lstrip('/')}"

        return data_payload

    except Exception as e:
        return {"Error": str(e)}

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse("favicon.ico")

@app.get("/")
@limiter.limit("3/second")
async def home(request: Request):
    return {"Message": "Go To The EndPoint Moron /manga_id=id_number or /docs for swagger fastapi documentation"}

@app.get("/manga_id={manga_id}")
@limiter.limit("3/second")
async def getData(request: Request, manga_id: int):
    return await getManga(manga_id)
