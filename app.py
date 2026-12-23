import os
import sqlite3
from functools import wraps

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, jsonify, abort
)
from werkzeug.security import generate_password_hash, check_password_hash

import config

app = Flask(__name__)
app.secret_key = config.SECRET_KEY

os.makedirs(os.path.dirname(config.DATABASE) or ".", exist_ok=True)


# ============== DATABASE CONNECTION ==============

def get_db():
    db = sqlite3.connect(config.DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    db = get_db()

    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        department TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'student'
    );

    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        seller_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        description TEXT,
        category TEXT NOT NULL,
        price REAL NOT NULL,
        rent_price REAL DEFAULT 0,
        item_condition TEXT DEFAULT 'Good',
        image_url TEXT,
        listing_type TEXT DEFAULT 'buy',
        available INTEGER DEFAULT 1,
        FOREIGN KEY (seller_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        total REAL NOT NULL,
        status TEXT DEFAULT 'Placed',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        product_name TEXT NOT NULL,
        price REAL NOT NULL,
        purchase_type TEXT DEFAULT 'buy',
        FOREIGN KEY (order_id) REFERENCES orders(id)
    );

    CREATE TABLE IF NOT EXISTS exchange_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        offered_item TEXT NOT NULL,
        message TEXT,
        status TEXT DEFAULT 'Pending',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (product_id) REFERENCES products(id)
    );

    CREATE TABLE IF NOT EXISTS product_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        comment TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (product_id) REFERENCES products(id),
        FOREIGN KEY (user_id) REFERENCES users(id),
        UNIQUE(product_id, user_id)
    );
    """)

    # Add individual order status if it does not exist
    columns = [
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(order_items)"
        ).fetchall()
    ]

    if "status" not in columns:
        db.execute("""
            ALTER TABLE order_items
            ADD COLUMN status TEXT DEFAULT 'Placed'
        """)

    db.commit()
    db.close()


# ============== AUTHENTICATION ==============

def login_required(route):
    @wraps(route)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            flash("Please login first.", "warning")
            return redirect(url_for("login"))

        return route(*args, **kwargs)

    return wrapper


def admin_required(route):
    @wraps(route)
    @login_required
    def wrapper(*args, **kwargs):
        if session.get("role") != "admin":
            abort(403)

        return route(*args, **kwargs)

    return wrapper


# ============== HOME PAGE ==============

@app.route("/")
def index():
    db = get_db()

    search = request.args.get("search", "").strip()
    category = request.args.get("category", "").strip()

    query = """
        SELECT products.*, users.name AS seller_name
        FROM products
        JOIN users ON products.seller_id = users.id
        WHERE products.available = 1
    """

    params = []

    if search:
        query += """
            AND (
                products.name LIKE ?
                OR products.description LIKE ?
            )
        """
        params.extend([
            f"%{search}%",
            f"%{search}%"
        ])

    if category:
        query += " AND products.category = ?"
        params.append(category)

    query += " ORDER BY products.id DESC"

    products = db.execute(query, params).fetchall()

    categories = db.execute("""
        SELECT DISTINCT category
        FROM products
        ORDER BY category
    """).fetchall()

    db.close()

    return render_template(
        "index.html",
        products=products,
        categories=categories,
        search=search,
        selected_category=category
    )


# ============== PRODUCT DETAILS ==============

@app.route("/product/<int:product_id>")
def product_detail(product_id):
    db = get_db()

    product = db.execute("""
        SELECT products.*, users.name AS seller_name
        FROM products
        JOIN users ON products.seller_id = users.id
        WHERE products.id = ?
    """, (product_id,)).fetchone()

    if not product:
        db.close()
        abort(404)

    reviews = db.execute("""
        SELECT product_reviews.*, users.name AS reviewer_name
        FROM product_reviews
        JOIN users ON product_reviews.user_id = users.id
        WHERE product_reviews.product_id = ?
        ORDER BY product_reviews.created_at DESC
    """, (product_id,)).fetchall()

    rating_data = db.execute("""
        SELECT
            AVG(rating) AS average_rating,
            COUNT(*) AS total_reviews
        FROM product_reviews
        WHERE product_id = ?
    """, (product_id,)).fetchone()

    can_review = False
    already_reviewed = False

    if "user_id" in session:
        purchased = db.execute("""
            SELECT order_items.id
            FROM order_items
            JOIN orders
                ON order_items.order_id = orders.id
            WHERE order_items.product_id = ?
            AND orders.user_id = ?
            LIMIT 1
        """, (
            product_id,
            session["user_id"]
        )).fetchone()

        existing_review = db.execute("""
            SELECT id
            FROM product_reviews
            WHERE product_id = ?
            AND user_id = ?
        """, (
            product_id,
            session["user_id"]
        )).fetchone()

        can_review = bool(purchased) and not bool(existing_review)
        already_reviewed = bool(existing_review)

    db.close()

    return render_template(
        "product.html",
        product=product,
        reviews=reviews,
        average_rating=rating_data["average_rating"],
        total_reviews=rating_data["total_reviews"],
        can_review=can_review,
        already_reviewed=already_reviewed
    )


# ============== SUBMIT PRODUCT REVIEW ==============

@app.route(
    "/product/<int:product_id>/review",
    methods=["POST"]
)
@login_required
def submit_review(product_id):
    try:
        rating = int(request.form.get("rating", 0))
    except ValueError:
        flash("Please select a valid rating.", "danger")
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    comment = request.form.get("comment", "").strip()

    if rating < 1 or rating > 5:
        flash("Rating must be between 1 and 5.", "danger")
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    if not comment:
        flash("Please enter your review.", "warning")
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    db = get_db()

    product = db.execute("""
        SELECT id FROM products
        WHERE id = ?
    """, (product_id,)).fetchone()

    if not product:
        db.close()
        abort(404)

    purchased = db.execute("""
        SELECT order_items.id
        FROM order_items
        JOIN orders
            ON order_items.order_id = orders.id
        WHERE order_items.product_id = ?
        AND orders.user_id = ?
        LIMIT 1
    """, (
        product_id,
        session["user_id"]
    )).fetchone()

    if not purchased:
        db.close()
        flash(
            "Only buyers who purchased this product can review it.",
            "danger"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    try:
        db.execute("""
            INSERT INTO product_reviews
            (product_id, user_id, rating, comment)
            VALUES (?, ?, ?, ?)
        """, (
            product_id,
            session["user_id"],
            rating,
            comment
        ))

        db.commit()
        flash("Your review was submitted successfully!", "success")

    except sqlite3.IntegrityError:
        flash(
            "You have already reviewed this product.",
            "warning"
        )

    finally:
        db.close()

    return redirect(
        url_for("product_detail", product_id=product_id)
    )


# ============== REGISTER ==============

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        department = request.form.get("department", "").strip()

        if not all([name, email, password, department]):
            flash("Please fill in all fields.", "danger")
            return redirect(url_for("register"))

        if len(password) < 6:
            flash(
                "Password must have at least 6 characters.",
                "danger"
            )
            return redirect(url_for("register"))

        db = get_db()

        try:
            db.execute("""
                INSERT INTO users
                (name, email, password, department)
                VALUES (?, ?, ?, ?)
            """, (
                name,
                email,
                generate_password_hash(password),
                department
            ))

            db.commit()
            flash(
                "Registration successful! Please login.",
                "success"
            )
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("Email already registered.", "danger")

        finally:
            db.close()

    return render_template("register.html")


# ============== LOGIN ==============

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        db = get_db()

        user = db.execute("""
            SELECT * FROM users
            WHERE email = ?
        """, (email,)).fetchone()

        db.close()

        if user and check_password_hash(
            user["password"],
            password
        ):
            session.clear()

            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["role"] = user["role"]

            flash("Welcome to CampusLoop!", "success")
            return redirect(url_for("index"))

        flash("Invalid email or password.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have logged out.", "success")
    return redirect(url_for("index"))


# ============== SELL PRODUCT ==============

@app.route("/sell", methods=["GET", "POST"])
@login_required
def sell_product():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        category = request.form.get("category", "").strip()
        condition = request.form.get("item_condition", "Good")
        listing_type = request.form.get("listing_type", "buy")
        image_url = request.form.get("image_url", "").strip()

        try:
            price = float(request.form.get("price", 0))
            rent_price = float(request.form.get("rent_price", 0))
        except ValueError:
            flash("Enter valid prices.", "danger")
            return redirect(url_for("sell_product"))

        if (
            not name
            or not category
            or price < 0
            or rent_price < 0
            or listing_type not in [
                "buy", "rent", "both", "exchange"
            ]
        ):
            flash(
                "Please enter valid product details.",
                "danger"
            )
            return redirect(url_for("sell_product"))

        db = get_db()

        db.execute("""
            INSERT INTO products (
                seller_id, name, description, category,
                price, rent_price, item_condition,
                image_url, listing_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            session["user_id"],
            name,
            description,
            category,
            price,
            rent_price,
            condition,
            image_url,
            listing_type
        ))

        db.commit()
        db.close()

        flash(
            "Your product has been listed successfully!",
            "success"
        )

        return redirect(url_for("index"))

    return render_template(
        "product.html",
        product=None,
        selling=True
    )


# ============== EXCHANGE REQUEST ==============

@app.route("/exchange/<int:product_id>", methods=["POST"])
@login_required
def exchange_request(product_id):
    offered_item = request.form.get("offered_item", "").strip()
    message = request.form.get("message", "").strip()

    if not offered_item:
        flash(
            "Enter the item you want to exchange.",
            "warning"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    db = get_db()

    product = db.execute("""
        SELECT * FROM products
        WHERE id = ? AND available = 1
    """, (product_id,)).fetchone()

    if not product:
        db.close()
        abort(404)

    if product["seller_id"] == session["user_id"]:
        db.close()
        flash(
            "You cannot exchange your own listing.",
            "warning"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    if product["listing_type"] != "exchange":
        db.close()
        flash(
            "Exchange is not available for this product.",
            "warning"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    db.execute("""
        INSERT INTO exchange_requests
        (user_id, product_id, offered_item, message)
        VALUES (?, ?, ?, ?)
    """, (
        session["user_id"],
        product_id,
        offered_item,
        message
    ))

    db.commit()
    db.close()

    flash("Exchange request submitted!", "success")

    return redirect(
        url_for("product_detail", product_id=product_id)
    )


# ============== SELLER EXCHANGE REQUESTS ==============

@app.route("/exchange-requests")
@login_required
def exchange_requests():
    db = get_db()

    requests_list = db.execute("""
        SELECT
            exchange_requests.*,
            products.name AS product_name,
            products.image_url,
            users.name AS buyer_name,
            users.email AS buyer_email
        FROM exchange_requests
        JOIN products
            ON exchange_requests.product_id = products.id
        JOIN users
            ON exchange_requests.user_id = users.id
        WHERE products.seller_id = ?
        ORDER BY exchange_requests.created_at DESC
    """, (session["user_id"],)).fetchall()

    db.close()

    return render_template(
        "exchange_requests.html",
        requests_list=requests_list
    )


# ============== ACCEPT / REJECT EXCHANGE REQUEST ==============

@app.route(
    "/exchange-requests/update/<int:request_id>",
    methods=["POST"]
)
@login_required
def update_exchange_request(request_id):
    status = request.form.get("status")

    if status not in ["Accepted", "Rejected"]:
        abort(400)

    db = get_db()

    exchange = db.execute("""
        SELECT
            exchange_requests.id,
            exchange_requests.status
        FROM exchange_requests
        JOIN products
            ON exchange_requests.product_id = products.id
        WHERE exchange_requests.id = ?
        AND products.seller_id = ?
    """, (
        request_id,
        session["user_id"]
    )).fetchone()

    if not exchange:
        db.close()
        abort(403)

    if exchange["status"] != "Pending":
        db.close()
        flash("This request has already been processed.", "warning")
        return redirect(url_for("exchange_requests"))

    db.execute("""
        UPDATE exchange_requests
        SET status = ?
        WHERE id = ?
    """, (status, request_id))

    db.commit()
    db.close()

    flash(
        f"Exchange request {status.lower()} successfully!",
        "success"
    )

    return redirect(url_for("exchange_requests"))


# ============== BUYER MY EXCHANGE REQUESTS ==============

@app.route("/my-exchange-requests")
@login_required
def my_exchange_requests():
    db = get_db()

    requests_list = db.execute("""
        SELECT
            exchange_requests.*,
            products.name AS product_name,
            products.image_url,
            users.name AS seller_name
        FROM exchange_requests
        JOIN products
            ON exchange_requests.product_id = products.id
        JOIN users
            ON products.seller_id = users.id
        WHERE exchange_requests.user_id = ?
        ORDER BY exchange_requests.created_at DESC
    """, (session["user_id"],)).fetchall()

    db.close()

    return render_template(
        "my_exchange_requests.html",
        requests_list=requests_list
    )

# ============== CART ==============

@app.route("/cart")
@login_required
def cart():
    cart_items = session.get("cart", [])

    products = []
    total = 0

    db = get_db()

    for item in cart_items:
        product = db.execute("""
            SELECT * FROM products
            WHERE id = ? AND available = 1
        """, (item["product_id"],)).fetchone()

        if (
            not product
            or product["seller_id"] == session["user_id"]
        ):
            continue

        price = (
            product["rent_price"]
            if item["type"] == "rent"
            else product["price"]
        )

        if item["type"] == "rent" and price <= 0:
            continue

        products.append({
            "product": product,
            "type": item["type"],
            "price": price
        })

        total += price

    db.close()

    return render_template(
        "cart.html",
        products=products,
        total=total
    )


@app.route("/cart/add/<int:product_id>", methods=["POST"])
@login_required
def add_to_cart(product_id):
    purchase_type = request.form.get("purchase_type", "buy")

    if purchase_type not in ["buy", "rent"]:
        abort(400)

    db = get_db()

    product = db.execute("""
        SELECT * FROM products
        WHERE id = ? AND available = 1
    """, (product_id,)).fetchone()

    db.close()

    if not product:
        abort(404)

    if product["seller_id"] == session["user_id"]:
        flash(
            "You cannot purchase your own product.",
            "warning"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    if purchase_type == "rent" and product["rent_price"] <= 0:
        flash("Rent is not available.", "warning")
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    if product["listing_type"] not in ["buy", "rent", "both"]:
        flash(
            "This product cannot be purchased.",
            "warning"
        )
        return redirect(
            url_for("product_detail", product_id=product_id)
        )

    cart_items = session.get("cart", [])

    cart_items.append({
        "product_id": product_id,
        "type": purchase_type
    })

    session["cart"] = cart_items

    flash("Product added to cart!", "success")
    return redirect(url_for("cart"))


@app.route("/cart/remove/<int:index>", methods=["POST"])
@login_required
def remove_from_cart(index):
    cart_items = session.get("cart", [])

    if 0 <= index < len(cart_items):
        cart_items.pop(index)

    session["cart"] = cart_items
    return redirect(url_for("cart"))


# ============== CHECKOUT ==============

@app.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    cart_items = session.get("cart", [])

    if not cart_items:
        flash("Your cart is empty.", "warning")
        return redirect(url_for("cart"))

    db = get_db()

    valid_items = []
    total = 0

    for item in cart_items:
        product = db.execute("""
            SELECT * FROM products
            WHERE id = ? AND available = 1
        """, (item["product_id"],)).fetchone()

        if (
            not product
            or product["seller_id"] == session["user_id"]
        ):
            continue

        price = (
            product["rent_price"]
            if item["type"] == "rent"
            else product["price"]
        )

        if item["type"] == "rent" and price <= 0:
            continue

        valid_items.append((
            product,
            item["type"],
            price
        ))

        total += price

    if not valid_items:
        db.close()
        session["cart"] = []

        flash(
            "No available products in your cart.",
            "warning"
        )
        return redirect(url_for("cart"))

    if request.method == "POST":
        cursor = db.execute("""
            INSERT INTO orders (user_id, total)
            VALUES (?, ?)
        """, (
            session["user_id"],
            total
        ))

        order_id = cursor.lastrowid

        for product, purchase_type, price in valid_items:
            db.execute("""
                INSERT INTO order_items
                (
                    order_id, product_id,
                    product_name, price, purchase_type
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                order_id,
                product["id"],
                product["name"],
                price,
                purchase_type
            ))

            if purchase_type == "buy":
                db.execute("""
                    UPDATE products
                    SET available = 0
                    WHERE id = ?
                """, (product["id"],))

        db.commit()
        db.close()

        session["cart"] = []

        flash("Order placed successfully!", "success")
        return redirect(url_for("orders"))

    db.close()

    return render_template(
        "checkout.html",
        products=valid_items,
        total=total
    )


# ============== BUYER MY ORDERS ==============

@app.route("/orders")
@login_required
def orders():
    db = get_db()

    user_orders = db.execute("""
        SELECT * FROM orders
        WHERE user_id = ?
        ORDER BY id DESC
    """, (session["user_id"],)).fetchall()

    order_items = {}

    for order in user_orders:
        order_items[order["id"]] = db.execute("""
            SELECT * FROM order_items
            WHERE order_id = ?
        """, (order["id"],)).fetchall()

    db.close()

    return render_template(
        "orders.html",
        orders=user_orders,
        order_items=order_items
    )


# ============== SELLER MY SALES ==============

@app.route("/my-sales")
@login_required
def my_sales():
    db = get_db()

    sales = db.execute("""
        SELECT
            order_items.id AS item_id,
            order_items.order_id,
            order_items.product_id,
            order_items.product_name,
            order_items.price,
            order_items.purchase_type,
            order_items.status,
            orders.created_at,
            users.name AS buyer_name
        FROM order_items
        JOIN orders
            ON order_items.order_id = orders.id
        JOIN products
            ON order_items.product_id = products.id
        JOIN users
            ON orders.user_id = users.id
        WHERE products.seller_id = ?
        ORDER BY orders.created_at DESC
    """, (session["user_id"],)).fetchall()

    db.close()

    return render_template(
        "my_sales.html",
        sales=sales
    )


# ============== SELLER ORDER STATUS UPDATE ==============

@app.route(
    "/my-sales/update/<int:item_id>",
    methods=["POST"]
)
@login_required
def update_seller_order(item_id):
    status = request.form.get("status")

    allowed_statuses = [
        "Processing",
        "Ready for Pickup",
        "Completed",
        "Cancelled"
    ]

    if status not in allowed_statuses:
        abort(400)

    db = get_db()

    sale = db.execute("""
        SELECT
            order_items.id,
            order_items.product_id,
            order_items.purchase_type,
            order_items.status
        FROM order_items
        JOIN products
            ON order_items.product_id = products.id
        WHERE order_items.id = ?
        AND products.seller_id = ?
    """, (
        item_id,
        session["user_id"]
    )).fetchone()

    if not sale:
        db.close()
        abort(403)

    if sale["status"] in ["Completed", "Cancelled"]:
        db.close()
        flash(
            "This order is already closed.",
            "warning"
        )
        return redirect(url_for("my_sales"))

    db.execute("""
        UPDATE order_items
        SET status = ?
        WHERE id = ?
    """, (
        status,
        item_id
    ))

    if (
        status == "Cancelled"
        and sale["purchase_type"] == "buy"
    ):
        db.execute("""
            UPDATE products
            SET available = 1
            WHERE id = ?
        """, (sale["product_id"],))

    db.commit()
    db.close()

    flash(
        "Order status updated successfully!",
        "success"
    )

    return redirect(url_for("my_sales"))


# ============== ADMIN DASHBOARD ==============

@app.route("/admin")
@admin_required
def admin():
    db = get_db()

    users = db.execute("""
        SELECT id, name, email, department, role
        FROM users
    """).fetchall()

    products = db.execute("""
        SELECT products.*, users.name AS seller_name
        FROM products
        JOIN users ON users.id = products.seller_id
        ORDER BY products.id DESC
    """).fetchall()

    all_orders = db.execute("""
        SELECT orders.*, users.name AS customer_name
        FROM orders
        JOIN users ON users.id = orders.user_id
        ORDER BY orders.id DESC
    """).fetchall()

    db.close()

    return render_template(
        "admin.html",
        users=users,
        products=products,
        orders=all_orders
    )


@app.route(
    "/admin/order/<int:order_id>/status",
    methods=["POST"]
)
@admin_required
def update_order_status(order_id):
    status = request.form.get("status")

    allowed = [
        "Placed",
        "Processing",
        "Ready for Pickup",
        "Completed",
        "Cancelled"
    ]

    if status not in allowed:
        abort(400)

    db = get_db()

    db.execute("""
        UPDATE orders
        SET status = ?
        WHERE id = ?
    """, (
        status,
        order_id
    ))

    db.commit()
    db.close()

    flash("Order status updated.", "success")
    return redirect(url_for("admin"))


# ============== REST API ==============

@app.route("/api/products")
def api_products():
    db = get_db()

    products = db.execute("""
        SELECT
            id, name, description, category,
            price, rent_price, item_condition, listing_type
        FROM products
        WHERE available = 1
        ORDER BY id DESC
    """).fetchall()

    db.close()

    return jsonify([
        dict(product)
        for product in products
    ])


@app.route("/api/products/<int:product_id>")
def api_product_detail(product_id):
    db = get_db()

    product = db.execute("""
        SELECT
            id, name, description, category,
            price, rent_price, item_condition, listing_type
        FROM products
        WHERE id = ? AND available = 1
    """, (product_id,)).fetchone()

    db.close()

    if not product:
        return jsonify({
            "error": "Product not found"
        }), 404

    return jsonify(dict(product))


# ============== ERROR HANDLING ==============

@app.errorhandler(403)
def forbidden(error):
    return "Access denied. Admin permission required.", 403


@app.errorhandler(404)
def not_found(error):
    return "The requested page or product was not found.", 404


# ============== RUN APPLICATION ==============

if __name__ == "__main__":
    init_db()

    print("CampusLoop database ready!")

    app.run(debug=True)