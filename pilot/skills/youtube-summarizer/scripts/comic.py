import base64, json, subprocess, sys
from media_tools import ffmpeg, downloader
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from html import escape
import youtube_summarizer as yt

ROOT = Path(__file__).resolve().parent



def transcript(url):
    vid = yt.extract_video_id(url)
    if not vid:
        raise ValueError('Invalid video ID')
    data = yt.fetch_transcript(vid, ['en','de'], transcribe_fallback=True)
    rows = data.get('snippets')
    text = '\n'.join(f"[{s['start']:.2f}] {s['text']}" for s in rows) if rows else data['full_text']
    if not text.strip() or not data['snippet_count']:
        raise ValueError('Empty transcript')
    Path('transcript.txt').write_text(text, encoding='utf-8')
    print(vid, data.get('source','YouTube'), data['language_code'], len(text))


def render(plan, local=None):
    vid = yt.extract_video_id(plan['video'])
    pages = plan['pages']
    if not vid or not 1 <= len(pages) <= 24-int(bool(plan.get('summary'))):
        raise ValueError('Check the video ID and page count')
    times = {plan['cover']}
    for p in pages:
        if not 1 <= len(p['panels']) <= 3:
            raise ValueError('Use 1–3 panels per page')
        for t, caption in p['panels']:
            if len(caption)> (135 if len(p['panels'])==3 else 190):
                raise ValueError(f'Shorten the caption at {t}s')
            times.add(t)
    if any(type(t) not in (int,float) or not 0<=t<1e7 for t in times):
        raise ValueError('Enter the time in seconds')
    cache = Path(vid+'-frames'); cache.mkdir(exist_ok=True)
    def path(t): return cache/f'{float(t)}.jpg'
    missing = [t for t in sorted(times) if not path(t).exists()]
    if missing:
        src = local or subprocess.check_output([*downloader(),'--no-playlist','-f','bv[height<=1080][protocol=https]/b[height<=1080][protocol=https]/bv[height<=1080]/b','-g','https://youtu.be/'+vid],text=True).strip()
        def grab(t):
            tmp = path(t).with_suffix('.part.jpg')
            cmd = [ffmpeg(),'-loglevel','error','-y','-ss',str(t),'-threads','2','-i',src,'-frames:v','1','-q:v','2','-threads','1',str(tmp)]
            if subprocess.run(cmd,stderr=subprocess.DEVNULL,timeout=90).returncode or not tmp.exists() or not tmp.stat().st_size:
                raise RuntimeError(f'No frame at {t}s. Check the source and timestamp.')
            tmp.replace(path(t))
        with ThreadPoolExecutor(4) as pool: list(pool.map(grab,missing))
    def image(t):
        return '<img alt="" src="data:image/jpeg;base64,'+base64.b64encode(path(t).read_bytes()).decode()+'">'
    def short(s,n):
        if not s.strip() or len(s)>n: raise ValueError('Enter a caption of the required length. '+s)
        return escape(s)
    book = [f'<section class="cover">{image(plan["cover"])}<b>VIDEO ESSAY</b><h1>{short(plan["title"],48)}</h1></section>']
    if plan.get('summary'):
        book.append(f'<section class="intro"><b>AT A GLANCE</b><p>{short(plan["summary"],440)}</p></section>')
    for i,p in enumerate(pages):
        panels = p['panels']
        body = f'<h2>{short(p["title"],32)}</h2>'
        for t,cap in panels:
            style = 'quote' if (cap[:1], cap[-1:]) in (('“', '”'), ('„', '“')) else 'caption'
            body += f'<article>{image(t)}<small>{int(t)//60}:{int(t)%60:02}</small><p class="{style}">{escape(cap)}</p></article>'
        book.append(f'<section class="n{len(panels)} v{i%2}">{body}</section>')
    def asset(name): return (ROOT/name).read_text(encoding='utf-8')
    font = base64.b64encode((ROOT/'OpenSans-Bold.ttf').read_bytes()).decode()
    html = asset('reader.html').replace('FONT_DATA',font).replace('<!--BOOK-->',''.join(book))
    output = Path('comic.html').resolve()
    output.write_text(html+'\n<!--'+asset('OFL.txt')+'-->', encoding='utf-8')
    print(len(book),'pages',output.as_uri())

if __name__=='__main__':
    if sys.argv[1]=='transcript': transcript(sys.argv[2])
    elif sys.argv[1]=='build': render(json.loads(Path(sys.argv[2]).read_text(encoding='utf-8-sig')),*sys.argv[3:])
    else: raise SystemExit('transcript URL | build plan.json [local video]')
