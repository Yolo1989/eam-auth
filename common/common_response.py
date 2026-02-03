from rest_framework.response import Response


class APIResponse(Response):
    def __init__(self, code=200, msg='成功', status=None, headers=None, **kwargs):
        data = {'code': code, 'msg': msg}
        if kwargs:
            data.update(kwargs)
        super().__init__(data=data, headers=headers, status=status)
