"""
build_floor_plan_display_images -- Generate downscaled copies of floor plan
section images for the web pages.

The original section images are print resolution (e.g. 9917x7017). Decoding one
of those in a browser can take 130-260 MB of memory, which makes low-memory
desktops fail to render the floor plan even though phones cope.

This command writes a max-`--max-px` copy to
`static/floor_plans/display/<original-name>.png`. `FloorPlanSection.display_url`
automatically uses that copy when it exists, otherwise it falls back to the
original image.

Usage:
    python manage.py build_floor_plan_display_images
    python manage.py build_floor_plan_display_images --max-px 4000 --force
"""
import io
import os

from django.conf import settings
from django.core.management.base import BaseCommand

from events.models import FloorPlanSection

DEFAULT_MAX_PX = 4000


class Command(BaseCommand):
    help = 'Generate downscaled floor plan images for browser display'

    def add_arguments(self, parser):
        parser.add_argument(
            '--max-px',
            type=int,
            default=DEFAULT_MAX_PX,
            help=f'Maximum width/height in pixels (default {DEFAULT_MAX_PX})',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Regenerate even if the display image already exists',
        )

    def handle(self, *args, **options):
        try:
            from PIL import Image
        except ImportError:
            self.stderr.write('Pillow is not installed; skipping display images')
            return

        out_dir = os.path.join(str(settings.BASE_DIR), 'static', 'floor_plans', 'display')
        os.makedirs(out_dir, exist_ok=True)

        try:
            sections = list(
                FloorPlanSection.objects.exclude(section_image='')
                .exclude(section_image__isnull=True)
            )
        except Exception as exc:  # database may not be available at build time
            self.stderr.write(f'Could not query floor plan sections: {exc}')
            return

        if not sections:
            self.stdout.write('No floor plan sections found')
            return

        made = 0
        for section in sections:
            try:
                if self._build_one(Image, section, out_dir, options['max_px'], options['force']):
                    made += 1
            except Exception as exc:
                self.stderr.write(f'  {section.name or section.pk}: {exc}')

        self.stdout.write(self.style.SUCCESS(f'Generated {made} display image(s)'))

    def _build_one(self, Image, section, out_dir, max_px, force):
        base = os.path.splitext(os.path.basename(section.section_image.name))[0]
        out_path = os.path.join(out_dir, f'{base}.png')
        if os.path.exists(out_path) and not force:
            self.stdout.write(f'  {base}: already exists')
            return False

        self.stdout.write(f'  {base}: loading...')
        image = self._open_image(Image, section)

        # thumbnail() keeps the aspect ratio and frees the full-size bitmap as
        # soon as the smaller copy has been produced.
        image.thumbnail((max_px, max_px), Image.LANCZOS)

        if image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info):
            image = image.convert('RGBA')
            background = Image.new('RGB', image.size, (255, 255, 255))
            background.paste(image, mask=image.split()[-1])
            image = background
        else:
            image = image.convert('RGB')

        image.save(out_path, format='PNG', optimize=True)
        self.stdout.write(
            self.style.SUCCESS(f'  {base}: {image.width}x{image.height} -> {out_path}')
        )
        image.close()
        return True

    def _open_image(self, Image, section):
        field = section.section_image
        # Local development: read the file directly so we do not copy it.
        try:
            if field.path and os.path.exists(field.path):
                return Image.open(field.path)
        except (NotImplementedError, ValueError, OSError):
            pass

        # S3/R2: stream the bytes through storage (uses the configured keys).
        with field.storage.open(field.name, 'rb') as handle:
            data = handle.read()
        return Image.open(io.BytesIO(data))
