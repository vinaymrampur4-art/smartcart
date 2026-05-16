# pyre-ignore-all-errors
import os
import random
from datetime import datetime, timedelta
from dotenv import load_dotenv
from flask import Flask, render_template, redirect, url_for, session, request, flash, jsonify, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import razorpay

# ML imports
try:
    from ml_models import SalesForecaster, InventoryRiskPredictor, DynamicPricer, generate_synthetic_sales
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'smartcheckout_secret_key')

# Database config
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# Flask-Login config
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message_category = "error"

# Razorpay config
RAZORPAY_KEY_ID = os.environ.get('RAZORPAY_KEY_ID', 'rzp_test_dummy')
RAZORPAY_KEY_SECRET = os.environ.get('RAZORPAY_KEY_SECRET', 'dummy_secret')
try:
    razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
except:
    razorpay_client = None

# -----------------------
# Models
# -----------------------
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    loyalty_points = db.Column(db.Integer, default=0)
    cart_items = db.relationship('CartItem', backref='user', lazy=True)
    orders = db.relationship('Order', backref='user', lazy=True)
    wishlists = db.relationship('Wishlist', backref='user', lazy=True)

class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    price = db.Column(db.Float)
    emoji = db.Column(db.String(10))
    category = db.Column(db.String(50), default='General')

class CartItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    quantity = db.Column(db.Integer, default=1)
    product = db.relationship('Product')

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    total_amount = db.Column(db.Float, nullable=False)
    razorpay_order_id = db.Column(db.String(100))
    razorpay_payment_id = db.Column(db.String(100))
    status = db.Column(db.String(20), default='Created')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    points_earned = db.Column(db.Integer, default=0)
    points_redeemed = db.Column(db.Integer, default=0)
    discount_amount = db.Column(db.Float, default=0)

class Wishlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    added_at = db.Column(db.DateTime, default=datetime.utcnow)
    product = db.relationship('Product')

class SalesRecord(db.Model):
    """Synthetic + real sales history for ML models."""
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    quantity_sold = db.Column(db.Integer, default=0)
    stock_level = db.Column(db.Integer, default=100)
    product = db.relationship('Product')

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

# -----------------------
# Auth Routes
# -----------------------
@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'error')
            return redirect(url_for('register'))
        new_user = User(username=username, password_hash=generate_password_hash(password))
        db.session.add(new_user)
        db.session.commit()
        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            return redirect(url_for('home'))
        else:
            flash('Invalid username or password.', 'error')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('home'))

# -----------------------
# Utility functions
# -----------------------
def get_cart_count():
    if current_user.is_authenticated:
        return sum(item.quantity for item in current_user.cart_items)
    return 0

def get_wishlist_ids():
    if current_user.is_authenticated:
        return [w.product_id for w in current_user.wishlists]
    return []

@app.context_processor
def inject_globals():
    return dict(
        cart_count=get_cart_count(),
        wishlist_ids=get_wishlist_ids(),
        loyalty_points=current_user.loyalty_points if current_user.is_authenticated else 0
    )

# -----------------------
# Home / Search / Filter
# -----------------------
@app.route('/')
def home():
    query = request.args.get('q', '').strip()
    category = request.args.get('category', '').strip()
    
    products = Product.query
    if query:
        products = products.filter(Product.name.ilike(f'%{query}%'))
    if category:
        products = products.filter(Product.category == category)
    products = products.all()
    
    categories = db.session.query(Product.category).distinct().order_by(Product.category).all()
    categories = [c[0] for c in categories]
    
    return render_template('index.html', products=products, categories=categories,
                           current_query=query, current_category=category)

# -----------------------
# Cart Routes
# -----------------------
@app.route('/add/<int:id>')
@login_required
def add_to_cart(id):
    product = db.session.get(Product, id)
    if product:
        cart_item = CartItem.query.filter_by(user_id=current_user.id, product_id=id).first()
        if cart_item:
            cart_item.quantity += 1
        else:
            cart_item = CartItem(user_id=current_user.id, product_id=id, quantity=1)
            db.session.add(cart_item)
        db.session.commit()
    return redirect(url_for('home'))

@app.route('/remove/<int:id>')
@login_required
def remove_from_cart(id):
    cart_item = db.session.get(CartItem, id)
    if cart_item and cart_item.user_id == current_user.id:
        db.session.delete(cart_item)
        db.session.commit()
    return redirect(url_for('view_cart'))

@app.route('/cart')
@login_required
def view_cart():
    cart_items = current_user.cart_items
    total = sum(item.product.price * item.quantity for item in cart_items)
    return render_template('cart.html', cart=cart_items, total=total)

@app.route('/scan/<int:id>')
@login_required
def scan_product(id):
    product = db.session.get(Product, id)
    if product:
        cart_item = CartItem.query.filter_by(user_id=current_user.id, product_id=id).first()
        if cart_item:
            cart_item.quantity += 1
        else:
            cart_item = CartItem(user_id=current_user.id, product_id=id, quantity=1)
            db.session.add(cart_item)
        db.session.commit()
    return redirect(url_for('view_cart'))

@app.route('/scanner')
def scanner():
    return render_template('scanner.html')

# -----------------------
# Wishlist Routes
# -----------------------
@app.route('/wishlist')
@login_required
def view_wishlist():
    items = Wishlist.query.filter_by(user_id=current_user.id).order_by(Wishlist.added_at.desc()).all()
    return render_template('wishlist.html', items=items)

@app.route('/wishlist/add/<int:id>')
@login_required
def add_to_wishlist(id):
    product = db.session.get(Product, id)
    if product:
        existing = Wishlist.query.filter_by(user_id=current_user.id, product_id=id).first()
        if not existing:
            db.session.add(Wishlist(user_id=current_user.id, product_id=id))
            db.session.commit()
    return redirect(request.referrer or url_for('home'))

@app.route('/wishlist/remove/<int:id>')
@login_required
def remove_from_wishlist(id):
    item = Wishlist.query.filter_by(user_id=current_user.id, product_id=id).first()
    if item:
        db.session.delete(item)
        db.session.commit()
    return redirect(request.referrer or url_for('view_wishlist'))

# -----------------------
# Payment Routes
# -----------------------
@app.route('/payment')
@login_required
def payment():
    cart_items = current_user.cart_items
    if not cart_items:
        return redirect(url_for('view_cart'))
    
    total = sum(item.product.price * item.quantity for item in cart_items)
    
    # Loyalty points redemption
    max_redeemable = min(current_user.loyalty_points, int(total))  # 1 point = ₹1
    redeem_points = int(request.args.get('redeem', 0))
    redeem_points = max(0, min(redeem_points, max_redeemable))
    discount = redeem_points
    final_total = total - discount
    
    # Create Razorpay Order
    razorpay_order_id = ""
    if razorpay_client:
        try:
            order_amount = int(final_total * 100)
            order_currency = 'INR'
            order_receipt = f'order_rcptid_{current_user.id}_{random.randint(1000, 9999)}'
            notes = {'user_id': current_user.id}
            
            razorpay_order = razorpay_client.order.create({
                'amount': order_amount,
                'currency': order_currency,
                'receipt': order_receipt,
                'notes': notes
            })
            razorpay_order_id = razorpay_order['id']
        except Exception as e:
            print(f"Razorpay Error: {e}")
            
    return render_template('payment.html', cart=cart_items, total=total,
                           final_total=final_total, discount=discount,
                           redeem_points=redeem_points, max_redeemable=max_redeemable,
                           razorpay_order_id=razorpay_order_id, 
                           razorpay_key_id=RAZORPAY_KEY_ID)

@app.route('/payment/success', methods=['POST'])
@login_required
def payment_success():
    razorpay_payment_id = request.form.get('razorpay_payment_id', 'dummy_pay_id')
    razorpay_order_id = request.form.get('razorpay_order_id', 'dummy_order_id')
    redeem_points = int(request.form.get('redeem_points', 0))
    
    cart_items = current_user.cart_items
    if not cart_items:
        return redirect(url_for('home'))
        
    total = sum(item.product.price * item.quantity for item in cart_items)
    
    # Apply loyalty discount
    redeem_points = max(0, min(redeem_points, current_user.loyalty_points, int(total)))
    discount = redeem_points
    final_total = total - discount
    
    # Calculate points earned (1 point per ₹10 spent)
    points_earned = int(final_total // 10)
    
    # Create Order
    new_order = Order(
        user_id=current_user.id,
        total_amount=final_total,
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        status='Paid',
        points_earned=points_earned,
        points_redeemed=redeem_points,
        discount_amount=discount
    )
    db.session.add(new_order)
    
    # Update loyalty points
    current_user.loyalty_points = current_user.loyalty_points - redeem_points + points_earned
    
    # Clear Cart
    for item in cart_items:
        db.session.delete(item)
        
    db.session.commit()
    
    return redirect(url_for('order_success', order_id=new_order.id))

@app.route('/order-success/<int:order_id>')
@login_required
def order_success(order_id):
    order = db.session.get(Order, order_id)
    if not order:
        abort(404)
    if order.user_id != current_user.id:
        return redirect(url_for('home'))
    return render_template('success.html', order=order)

# -----------------------
# Order History
# -----------------------
@app.route('/orders')
@login_required
def order_history():
    orders = Order.query.filter_by(user_id=current_user.id).order_by(Order.created_at.desc()).all()
    return render_template('orders.html', orders=orders)

# -----------------------
# Loyalty Points
# -----------------------
@app.route('/loyalty')
@login_required
def loyalty():
    orders = Order.query.filter_by(user_id=current_user.id, status='Paid').order_by(Order.created_at.desc()).all()
    total_earned = sum(o.points_earned for o in orders)
    total_redeemed = sum(o.points_redeemed for o in orders)
    return render_template('loyalty.html', orders=orders, 
                           total_earned=total_earned, total_redeemed=total_redeemed)

# -----------------------
# Clear Cart
# -----------------------
@app.route('/clear')
@login_required
def clear_cart():
    for item in current_user.cart_items:
        db.session.delete(item)
    db.session.commit()
    return redirect(url_for('home'))

# -----------------------
# ML Dashboard
# -----------------------
@app.route('/ml-dashboard')
@login_required
def ml_dashboard():
    products = Product.query.order_by(Product.category, Product.name).all()
    return render_template('ml_dashboard.html', products=products, ml_available=ML_AVAILABLE)


def _get_sales_for_product(product_id: int) -> list:
    """Return sales records for a product (real DB records + cached synthetic)."""
    from sqlalchemy import func
    records = SalesRecord.query.filter_by(product_id=product_id).order_by(SalesRecord.date).all()
    if records:
        return [{'date': r.date, 'quantity_sold': r.quantity_sold} for r in records]
    return []


@app.route('/api/ml/forecast')
@login_required
def api_ml_forecast():
    if not ML_AVAILABLE:
        return jsonify({'error': 'ML libraries not installed'}), 503

    product_id = request.args.get('product_id', 1, type=int)
    product = db.session.get(Product, product_id)
    if not product:
        return jsonify({'error': 'Product not found'}), 404

    records = _get_sales_for_product(product_id)
    if not records:
        # Fall back to synthetic data
        records = generate_synthetic_sales(product_id, product.price)

    forecaster = SalesForecaster(n_forecast=7)
    forecaster.fit(records)
    forecast = forecaster.predict()
    historical = forecaster.get_historical_summary(records, days=14)

    return jsonify({
        'product_id': product_id,
        'product_name': product.name,
        'historical': historical,
        'forecast': forecast,
    })


@app.route('/api/ml/inventory')
@login_required
def api_ml_inventory():
    if not ML_AVAILABLE:
        return jsonify({'error': 'ML libraries not installed'}), 503

    products = Product.query.order_by(Product.name).all()
    predictor = InventoryRiskPredictor()
    results = []

    for p in products:
        records = _get_sales_for_product(p.id)
        if not records:
            records = generate_synthetic_sales(p.id, p.price)
        # Synthetic stock level: deterministic based on product id
        stock_level = SalesRecord.query.filter_by(product_id=p.id).order_by(
            SalesRecord.date.desc()).first()
        current_stock = stock_level.stock_level if stock_level else (50 + (p.id * 17) % 150)
        risk = predictor.predict(p.id, p.name, records, current_stock)
        risk['category'] = p.category
        risk['emoji'] = p.emoji
        results.append(risk)

    # Sort by risk severity
    risk_order = {'Critical': 0, 'High': 1, 'Medium': 2, 'Low': 3}
    results.sort(key=lambda x: risk_order.get(x['risk_level'], 4))
    return jsonify(results)


@app.route('/api/ml/pricing')
@login_required
def api_ml_pricing():
    if not ML_AVAILABLE:
        return jsonify({'error': 'ML libraries not installed'}), 503

    products = Product.query.order_by(Product.name).all()
    predictor = InventoryRiskPredictor()
    pricer = DynamicPricer()
    results = []

    for p in products:
        records = _get_sales_for_product(p.id)
        if not records:
            records = generate_synthetic_sales(p.id, p.price)
        stock_rec = SalesRecord.query.filter_by(product_id=p.id).order_by(
            SalesRecord.date.desc()).first()
        current_stock = stock_rec.stock_level if stock_rec else (50 + (p.id * 17) % 150)
        inv = predictor.predict(p.id, p.name, records, current_stock)
        pricing = pricer.recommend(
            p.id, p.name, p.price, records, current_stock,
            avg_daily_demand=inv['avg_daily_demand']
        )
        pricing['category'] = p.category
        pricing['emoji'] = p.emoji
        results.append(pricing)

    results.sort(key=lambda x: abs(x['adjustment_pct']), reverse=True)
    return jsonify(results)

# -----------------------
# Run App
# -----------------------
def _seed_sales_records():
    """Seed 90 days of synthetic sales history if table is empty."""
    if not ML_AVAILABLE:
        return
    if SalesRecord.query.count() > 0:
        return
    products = Product.query.all()
    today = datetime.now().date()
    start_date = today - timedelta(days=90)
    for p in products:
        records = generate_synthetic_sales(p.id, p.price, days=90)
        # Assign realistic stock levels
        base_stock = 50 + (p.id * 17) % 150
        for i, rec in enumerate(records):
            # Stock depletes over time then restocks periodically
            restock = 200 if i % 30 == 0 else 0
            depletion = rec['quantity_sold']
            base_stock = max(5, base_stock + restock - depletion)
            sr = SalesRecord(
                product_id=p.id,
                date=rec['date'],
                quantity_sold=rec['quantity_sold'],
                stock_level=base_stock
            )
            db.session.add(sr)
    db.session.commit()
    print(f"[ML] Seeded sales records for {len(products)} products.")


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        if Product.query.count() == 0:
            seed_data = [
                # Fruits & Vegetables
                {"name": "Apple", "emoji": "🍎", "price": 120, "category": "Fruits & Vegetables"},
                {"name": "Banana", "emoji": "🍌", "price": 60, "category": "Fruits & Vegetables"},
                {"name": "Orange", "emoji": "🍊", "price": 80, "category": "Fruits & Vegetables"},
                {"name": "Mango", "emoji": "🥭", "price": 150, "category": "Fruits & Vegetables"},
                {"name": "Grapes", "emoji": "🍇", "price": 100, "category": "Fruits & Vegetables"},
                {"name": "Pineapple", "emoji": "🍍", "price": 90, "category": "Fruits & Vegetables"},
                {"name": "Watermelon", "emoji": "🍉", "price": 80, "category": "Fruits & Vegetables"},
                {"name": "Tomato", "emoji": "🍅", "price": 50, "category": "Fruits & Vegetables"},
                {"name": "Potato", "emoji": "🥔", "price": 40, "category": "Fruits & Vegetables"},
                {"name": "Onion", "emoji": "🧅", "price": 50, "category": "Fruits & Vegetables"},
                {"name": "Carrot", "emoji": "🥕", "price": 60, "category": "Fruits & Vegetables"},
                {"name": "Cabbage", "emoji": "🥬", "price": 40, "category": "Fruits & Vegetables"},
                {"name": "Cauliflower", "emoji": "🥦", "price": 50, "category": "Fruits & Vegetables"},
                {"name": "Spinach", "emoji": "🌿", "price": 30, "category": "Fruits & Vegetables"},
                {"name": "Capsicum", "emoji": "🫑", "price": 70, "category": "Fruits & Vegetables"},
                # Dairy Products
                {"name": "Milk", "emoji": "🥛", "price": 60, "category": "Dairy Products"},
                {"name": "Curd", "emoji": "🥣", "price": 40, "category": "Dairy Products"},
                {"name": "Butter", "emoji": "🧈", "price": 55, "category": "Dairy Products"},
                {"name": "Cheese", "emoji": "🧀", "price": 120, "category": "Dairy Products"},
                {"name": "Paneer", "emoji": "🧊", "price": 100, "category": "Dairy Products"},
                {"name": "Ghee", "emoji": "🍯", "price": 500, "category": "Dairy Products"},
                {"name": "Flavored Milk", "emoji": "🧃", "price": 40, "category": "Dairy Products"},
                {"name": "Cream", "emoji": "🍦", "price": 80, "category": "Dairy Products"},
                # Bakery & Breakfast
                {"name": "Bread", "emoji": "🍞", "price": 40, "category": "Bakery & Breakfast"},
                {"name": "Buns", "emoji": "🍔", "price": 30, "category": "Bakery & Breakfast"},
                {"name": "Cake", "emoji": "🍰", "price": 300, "category": "Bakery & Breakfast"},
                {"name": "Biscuits", "emoji": "🍪", "price": 30, "category": "Bakery & Breakfast"},
                {"name": "Cookies", "emoji": "🍪", "price": 80, "category": "Bakery & Breakfast"},
                {"name": "Rusk", "emoji": "🥖", "price": 50, "category": "Bakery & Breakfast"},
                {"name": "Cereals", "emoji": "🥣", "price": 150, "category": "Bakery & Breakfast"},
                {"name": "Oats", "emoji": "🌾", "price": 120, "category": "Bakery & Breakfast"},
                {"name": "Jam", "emoji": "🍓", "price": 100, "category": "Bakery & Breakfast"},
                {"name": "Peanut Butter", "emoji": "🥜", "price": 180, "category": "Bakery & Breakfast"},
                # Staples & Grains
                {"name": "Rice", "emoji": "🍚", "price": 60, "category": "Staples & Grains"},
                {"name": "Wheat Flour (Atta)", "emoji": "🌾", "price": 50, "category": "Staples & Grains"},
                {"name": "Maida", "emoji": "🥡", "price": 40, "category": "Staples & Grains"},
                {"name": "Rava", "emoji": "🍚", "price": 45, "category": "Staples & Grains"},
                {"name": "Toor Dal", "emoji": "🍛", "price": 120, "category": "Staples & Grains"},
                {"name": "Moong Dal", "emoji": "🥘", "price": 110, "category": "Staples & Grains"},
                {"name": "Chana Dal", "emoji": "🍲", "price": 90, "category": "Staples & Grains"},
                {"name": "Sugar", "emoji": "🧂", "price": 45, "category": "Staples & Grains"},
                {"name": "Salt", "emoji": "🧂", "price": 20, "category": "Staples & Grains"},
                # Snacks & Packaged Foods
                {"name": "Chips", "emoji": "🥔", "price": 20, "category": "Snacks & Packaged Foods"},
                {"name": "Namkeen", "emoji": "🥨", "price": 50, "category": "Snacks & Packaged Foods"},
                {"name": "Instant Noodles", "emoji": "🍜", "price": 15, "category": "Snacks & Packaged Foods"},
                {"name": "Pasta", "emoji": "🍝", "price": 60, "category": "Snacks & Packaged Foods"},
                {"name": "Popcorn", "emoji": "🍿", "price": 40, "category": "Snacks & Packaged Foods"},
                {"name": "Ready-to-eat Meals", "emoji": "🍱", "price": 120, "category": "Snacks & Packaged Foods"},
                {"name": "Frozen Snacks", "emoji": "🥟", "price": 150, "category": "Snacks & Packaged Foods"},
                # Beverages
                {"name": "Water Bottle", "emoji": "💧", "price": 20, "category": "Beverages"},
                {"name": "Soft Drinks", "emoji": "🥤", "price": 40, "category": "Beverages"},
                {"name": "Fruit Juice", "emoji": "🧃", "price": 100, "category": "Beverages"},
                {"name": "Tea", "emoji": "☕", "price": 150, "category": "Beverages"},
                {"name": "Coffee", "emoji": "☕", "price": 250, "category": "Beverages"},
                {"name": "Green Tea", "emoji": "🍵", "price": 180, "category": "Beverages"},
                {"name": "Energy Drinks", "emoji": "🥫", "price": 110, "category": "Beverages"},
                # Personal Care
                {"name": "Soap", "emoji": "🧼", "price": 40, "category": "Personal Care"},
                {"name": "Shampoo", "emoji": "🧴", "price": 150, "category": "Personal Care"},
                {"name": "Conditioner", "emoji": "🧴", "price": 160, "category": "Personal Care"},
                {"name": "Toothpaste", "emoji": "🪥", "price": 80, "category": "Personal Care"},
                {"name": "Toothbrush", "emoji": "🪥", "price": 40, "category": "Personal Care"},
                {"name": "Facewash", "emoji": "🧴", "price": 120, "category": "Personal Care"},
                {"name": "Deodorant", "emoji": "🧯", "price": 200, "category": "Personal Care"},
                {"name": "Hair Oil", "emoji": "🥥", "price": 150, "category": "Personal Care"},
                # Household Items
                {"name": "Detergent Powder", "emoji": "🫧", "price": 120, "category": "Household Items"},
                {"name": "Dishwash Liquid", "emoji": "🧼", "price": 90, "category": "Household Items"},
                {"name": "Floor Cleaner", "emoji": "🪣", "price": 110, "category": "Household Items"},
                {"name": "Toilet Cleaner", "emoji": "🚽", "price": 85, "category": "Household Items"},
                {"name": "Garbage Bags", "emoji": "🗑️", "price": 60, "category": "Household Items"},
                {"name": "Tissue Paper", "emoji": "🧻", "price": 50, "category": "Household Items"},
                # Meat & Frozen
                {"name": "Chicken", "emoji": "🍗", "price": 250, "category": "Meat & Frozen"},
                {"name": "Fish", "emoji": "🐟", "price": 300, "category": "Meat & Frozen"},
                {"name": "Frozen Vegetables", "emoji": "🥦", "price": 120, "category": "Meat & Frozen"},
                {"name": "Ice Cream", "emoji": "🍨", "price": 180, "category": "Meat & Frozen"},
                {"name": "Frozen Nuggets", "emoji": "🍘", "price": 150, "category": "Meat & Frozen"},
                # Spices & Condiments
                {"name": "Turmeric Powder", "emoji": "🟡", "price": 50, "category": "Spices & Condiments"},
                {"name": "Chili Powder", "emoji": "🌶️", "price": 60, "category": "Spices & Condiments"},
                {"name": "Garam Masala", "emoji": "🥘", "price": 80, "category": "Spices & Condiments"},
                {"name": "Pepper", "emoji": "🧂", "price": 90, "category": "Spices & Condiments"},
                {"name": "Cooking Oil", "emoji": "🛢️", "price": 180, "category": "Spices & Condiments"},
                {"name": "Ketchup", "emoji": "🍅", "price": 110, "category": "Spices & Condiments"},
                {"name": "Sauces", "emoji": "🍶", "price": 90, "category": "Spices & Condiments"},
                {"name": "Pickles", "emoji": "🥒", "price": 100, "category": "Spices & Condiments"}
            ]
            for p in seed_data:
                db.session.add(Product(**p))
            db.session.commit()
        _seed_sales_records()
    app.run(debug=True)
