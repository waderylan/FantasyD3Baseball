"""Check image/fallback behavior in a real browser without application data.

Run: uv run python competition/browser_tests/identity_media.py --browser-channel chrome
Add --image PATH to check an actual captured transparent logo.
"""
import argparse
import base64
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / 'competition' / 'static' / 'competition'
TRANSPARENT_LOGO = b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80"><path fill="#d33" d="M0 0h25v80H0zM55 0h25v80H55z"/></svg>'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser-channel')
    parser.add_argument('--image', type=Path)
    parser.add_argument('--screenshots', type=Path)
    args = parser.parse_args()
    content = args.image.read_bytes() if args.image else TRANSPARENT_LOGO
    mime = 'image/png' if args.image else 'image/svg+xml'
    source = f'data:{mime};base64,' + base64.b64encode(content).decode()
    cases = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**({'channel': args.browser_channel} if args.browser_channel else {}))
        page = browser.new_page(viewport={'width': 390, 'height': 500})
        for kind in ('school', 'portrait'):
            classes = 'identity identity--large' + (' identity--school' if kind == 'school' else '')
            markup = f'<div class="{classes}"><span class="identity__media" aria-hidden="true"><span class="identity__initials">RPI</span></span><span class="identity__copy">Rensselaer Polytechnic Institute</span></div>'
            page.goto('about:blank')
            page.set_content(markup)
            page.add_style_tag(path=str(ASSETS / 'theme.css'))
            page.add_style_tag(path=str(ASSETS / 'media.css'))
            initials = page.locator('.identity__initials')
            assert initials.is_visible(), f'{kind}: missing image must keep initials'
            page.locator('.identity__media').evaluate('(e, src) => { const i = new Image(); i.src = src; e.append(i); }', source)
            page.wait_for_function('document.querySelector("img").complete && document.querySelector("img").naturalWidth > 0')
            # Exercise images that finished before the deferred script runs.
            page.add_script_tag(path=str(ASSETS / 'media.js'))
            assert not initials.is_visible(), f'{kind}: loaded transparent image must hide initials'
            image_info = page.locator('img').evaluate('''i => { const c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight; const x = c.getContext('2d'); x.drawImage(i, 0, 0); const p = x.getImageData(0, 0, c.width, c.height).data; let transparent = 0; for (let n = 3; n < p.length; n += 4) if (p[n] === 0) transparent++; return {width: c.width, height: c.height, transparent}; }''')
            assert image_info['transparent'] > 0, 'Test logo must contain transparent pixels'
            cases.append({'kind': kind, 'case': 'cached success', **image_info})
            if args.screenshots:
                args.screenshots.mkdir(parents=True, exist_ok=True)
                for theme in ('light', 'dark'):
                    page.locator('html').evaluate('(e, theme) => e.dataset.theme = theme', theme)
                    page.screenshot(path=str(args.screenshots / f'{kind}-{theme}.png'))
            # A failure after successful loading must restore the fallback too.
            page.locator('img').evaluate('i => i.src = "data:image/png;base64,invalid"')
            page.wait_for_function('!document.querySelector("img")')
            assert initials.is_visible(), f'{kind}: failed replacement must restore initials'
            cases.append({'kind': kind, 'case': 'failed replacement'})
            # Delegated listeners must handle images added after script setup.
            page.locator('.identity__media').evaluate('(e, src) => { const i = new Image(); e.append(i); i.src = src; }', source)
            page.wait_for_function('document.querySelector("img")?.classList.contains("is-loaded")')
            assert not initials.is_visible(), f'{kind}: newly loaded image must hide initials'
            cases.append({'kind': kind, 'case': 'asynchronous success'})
            # Exercise an error that completed before the deferred script runs.
            page.goto('about:blank')
            page.set_content(markup.replace('</span><span class="identity__copy">', '<img src="data:image/png;base64,invalid"></span><span class="identity__copy">'))
            page.add_style_tag(path=str(ASSETS / 'theme.css'))
            page.add_style_tag(path=str(ASSETS / 'media.css'))
            page.wait_for_function('document.querySelector("img").complete')
            page.add_script_tag(path=str(ASSETS / 'media.js'))
            assert page.locator('.identity__initials').is_visible(), f'{kind}: cached error must keep initials'
            assert page.locator('img').count() == 0
            cases.append({'kind': kind, 'case': 'cached error'})
        browser.close()
    print(json.dumps({'passed': len(cases), 'cases': cases}))


if __name__ == '__main__':
    main()
