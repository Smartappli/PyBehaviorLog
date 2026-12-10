"""Write a reproducibility bundle for an existing project."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.management.base import BaseCommand, CommandError

from tracker.models import Project
from tracker.views import build_reproducibility_bundle


class Command(BaseCommand):
    """Save a project and its observation files in a ZIP archive."""

    help = 'Export a PyBehaviorLog reproducibility bundle for a project.'

    def add_arguments(self, parser):
        """Accept a project ID and the destination archive path."""
        parser.add_argument('project_id', type=int)
        parser.add_argument('--output', type=Path, required=True)

    def handle(self, *args, **options):
        """Resolve the project and write its bundle to the requested path."""
        try:
            project = Project.objects.select_related('owner').get(pk=options['project_id'])
        except Project.DoesNotExist as exc:
            raise CommandError('Project not found.') from exc

        output: Path = options['output']
        output.parent.mkdir(parents=True, exist_ok=True)
        bundle = build_reproducibility_bundle(project)

        with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
            for name, content in bundle.items():
                archive.writestr(name, content)
        self.stdout.write(self.style.SUCCESS(f'Bundle written to {output}'))
