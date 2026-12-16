
from decimal import Decimal, InvalidOperation

from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed

from supabase_client import supabase
from auth_utils import verify_supabase_token


# Product IDs used by the customer dashboard.
# Prices here are used to check that the Supabase catalogue matches.
PRODUCT_CATALOGUE = {
    1: {"name": "Fresh Tomatoes", "size": "250g", "price": 100},
    2: {"name": "Fresh Carrots", "size": "1kg", "price": 2000},
    3: {"name": "Fresh Spinach", "size": "1kg", "price": 1200},
    4: {"name": "Green Pepper", "size": "1 piece", "price": 100},
    5: {"name": "Sweet Bananas", "size": "1 piece", "price": 100},
    6: {"name": "Red Apples", "size": "1 piece", "price": 500},
    7: {"name": "Fresh Avocado", "size": "1 piece", "price": 500},
    8: {"name": "Fresh Oranges", "size": "1 piece", "price": 400},
    9: {"name": "Potato Chips", "size": "Small packet", "price": 1500},
    10: {"name": "Chocolate Donut", "size": "1 piece", "price": 1000},
    11: {"name": "Chocolate Croissant", "size": "1 piece", "price": 500},
    12: {"name": "Instant Noodles", "size": "70g", "price": 600},
    13: {"name": "Whole Milk", "size": "1 litre", "price": 1000},
    14: {"name": "Fresh Milk", "size": "500ml", "price": 700},
    15: {"name": "Vanilla Ice Cream", "size": "250ml", "price": 400},
    16: {"name": "Chocolate Ice Cream", "size": "500ml", "price": 800},
    17: {"name": "Strawberry Ice Cream", "size": "500ml", "price": 700},
}


def get_authenticated_user(request):
    auth_header = request.headers.get("Authorization", "")

    if not auth_header.startswith("Bearer "):
        raise AuthenticationFailed("Login token required.")

    token = auth_header.split(" ", 1)[1]
    return verify_supabase_token(token)


def verify_staff(user_id):
    result = (
        supabase.table("staff_roles")
        .select("role")
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )

    return bool(
        result.data
        and result.data[0]["role"] in ["cashier", "admin"]
    )


def get_database_product(dashboard_id):
    item = PRODUCT_CATALOGUE.get(dashboard_id)

    if not item:
        raise ValueError(f"Unknown product ID: {dashboard_id}")

    result = (
        supabase.table("products")
        .select("id, name, size, price, is_available")
        .eq("name", item["name"])
        .eq("size", item["size"])
        .eq("is_available", True)
        .execute()
    )

    matches = result.data or []

    # Use the actual database price, not a price sent by the browser.
    matches = [
        product for product in matches
        if Decimal(str(product["price"])) == Decimal(str(item["price"]))
    ]

    if not matches:
        raise ValueError(
            f"{item['name']} ({item['size']}) was not found "
            "with the expected price in the Supabase products table."
        )

    # Duplicate records are acceptable only when their prices match.
    return matches[0]


@api_view(["POST"])
def create_order(request):
    try:
        user = get_authenticated_user(request)
        customer_id = user.get("sub")

        if not customer_id:
            raise AuthenticationFailed("Invalid customer account.")

        if request.data.get("payment_method", "cash") != "cash":
            return Response(
                {"error": "Only cash payment is available."},
                status=status.HTTP_400_BAD_REQUEST
            )

        cart_items = request.data.get("items", [])

        if not isinstance(cart_items, list) or not cart_items:
            return Response(
                {"error": "Your cart is empty."},
                status=status.HTTP_400_BAD_REQUEST
            )

        order_items = []
        total_amount = Decimal("0")

        # Validate every product before creating the order.
        for cart_item in cart_items:
            try:
                dashboard_id = int(cart_item.get("product_id"))
                quantity = int(cart_item.get("quantity"))
            except (TypeError, ValueError):
                return Response(
                    {"error": "Invalid product or quantity."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if quantity < 1 or quantity > 100:
                return Response(
                    {"error": "Quantity must be between 1 and 100."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            product = get_database_product(dashboard_id)
            unit_price = Decimal(str(product["price"]))
            subtotal = unit_price * quantity

            order_items.append({
                "product_id": product["id"],
                "product_name": product["name"],
                "quantity": quantity,
                "unit_price": float(unit_price),
                "subtotal": float(subtotal),
            })

            total_amount += subtotal

        # Create the pending cash order.
        order_result = (
            supabase.table("orders")
            .insert({
                "customer_id": customer_id,
                "total_amount": float(total_amount),
                "payment_method": "cash",
                "payment_status": "pending",
                "status": "pending",
            })
            .execute()
        )

        if not order_result.data:
            raise ValueError("Could not create the order.")

        order_id = order_result.data[0]["id"]

        try:
            for item in order_items:
                item["order_id"] = order_id

            supabase.table("order_items").insert(order_items).execute()

        except Exception:
            # Remove the incomplete order if its items could not be saved.
            supabase.table("order_items").delete().eq(
                "order_id", order_id
            ).execute()

            supabase.table("orders").delete().eq(
                "id", order_id
            ).execute()

            raise

        return Response(
            {
                "message": "Order placed. Please pay the cashier in cash.",
                "order_id": order_id,
                "total_amount": float(total_amount),
                "payment_method": "cash",
                "payment_status": "pending",
                "status": "pending",
            },
            status=status.HTTP_201_CREATED
        )

    except AuthenticationFailed:
        raise

    except Exception as error:
        return Response(
            {"error": str(error)},
            status=status.HTTP_400_BAD_REQUEST
        )


@api_view(["GET"])
def pending_orders(request):
    try:
        user = get_authenticated_user(request)
        user_id = user.get("sub")

        if not user_id or not verify_staff(user_id):
            return Response(
                {"error": "Staff access required."},
                status=status.HTTP_403_FORBIDDEN
            )

        result = (
            supabase.table("orders")
            .select("*")
            .eq("payment_status", "pending")
            .order("created_at", desc=True)
            .execute()
        )

        orders = result.data or []

        for order in orders:
            customer = (
                supabase.table("profiles")
                .select("first_name, last_name, email, phone")
                .eq("id", order["customer_id"])
                .limit(1)
                .execute()
            )

            items = (
                supabase.table("order_items")
                .select("*")
                .eq("order_id", order["id"])
                .execute()
            )

            order["customer"] = (
                customer.data[0] if customer.data else None
            )
            order["items"] = items.data or []

        return Response(
            {"pending_orders": orders},
            status=status.HTTP_200_OK
        )

    except AuthenticationFailed:
        raise

    except Exception:
        return Response(
            {"error": "Unable to load pending orders."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(["POST"])
def confirm_order(request, order_id):
    try:
        user = get_authenticated_user(request)
        user_id = user.get("sub")

        if not user_id or not verify_staff(user_id):
            return Response(
                {"error": "Only authorized staff can confirm payments."},
                status=status.HTTP_403_FORBIDDEN
            )

        # This database function updates the order and awards points
        # together, preventing duplicate awards.
        result = supabase.rpc(
            "confirm_cash_order",
            {"p_order_id": order_id}
        ).execute()

        return Response(
            {
                "message": "Cash payment confirmed and loyalty points awarded.",
                "result": result.data,
            },
            status=status.HTTP_200_OK
        )

    except AuthenticationFailed:
        raise

    except Exception:
        return Response(
            {
                "error": (
                    "Unable to confirm this order. "
                    "It may already be confirmed or the database function "
                    "may not have been created."
                )
            },
            status=status.HTTP_400_BAD_REQUEST
        )
