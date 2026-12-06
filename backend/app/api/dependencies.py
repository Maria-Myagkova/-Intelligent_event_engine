"""Select the working or isolated public-demo store for the request."""

def demo_request(request):
    return getattr(request.state, 'demo', False)

def event_store(request):
    return request.app.state.demo_store if demo_request(request) else request.app.state.store
