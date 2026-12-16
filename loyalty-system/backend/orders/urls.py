from django.urls import path
from .views import create_order, pending_orders, confirm_order

urlpatterns = [
    path('create/', create_order, name='create-order'),
    path('pending/', pending_orders, name='pending-orders'),
    path('<str:order_id>/confirm/', confirm_order, name='confirm-order'),
]