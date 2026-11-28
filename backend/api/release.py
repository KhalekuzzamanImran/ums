from django.conf import settings
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView


class ReleaseControlledView(APIView):
    release_setting = ""

    def initial(self, request, *args, **kwargs):
        if not getattr(settings, self.release_setting, False):
            raise NotFound
        super().initial(request, *args, **kwargs)
