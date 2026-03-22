import os
import random
from dotenv import load_dotenv
from flask import Flask, render_template, redirect, url_for, session, request, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import razorpay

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
    cart_items = db.relationship('CartItem', backref='user', lazy=True)
    orders = db.relationship('Order', backref='user', lazy=True)

class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    price = db.Column(db.Float)
    emoji = db.Column(db.String(10))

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

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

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

@app.context_processor
def inject_cart_count():
    return dict(cart_count=get_cart_count())

# -----------------------
# Routes
# -----------------------
@app.route('/')
def home():
    products = Product.query.all()
    return render_template('index.html', products=products)

@app.route('/add/<int:id>')
@login_required
def add_to_cart(id):
    product = Product.query.get(id)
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
    cart_item = CartItem.query.get(id)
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
    product = Product.query.get(id)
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

@app.route('/payment')
@login_required
def payment():
    cart_items = current_user.cart_items
    if not cart_items:
        return redirect(url_for('view_cart'))
    
    total = sum(item.product.price * item.quantity for item in cart_items)
    
    # Create Razorpay Order
    razorpay_order_id = ""
    if razorpay_client:
        try:
            order_amount = int(total * 100) # strictly in paise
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
                           razorpay_order_id=razorpay_order_id, 
                           razorpay_key_id=RAZORPAY_KEY_ID)

@app.route('/payment/success', methods=['POST'])
@login_required
def payment_success():
    # In a real app, verify signature here.
    razorpay_payment_id = request.form.get('razorpay_payment_id', 'dummy_pay_id')
    razorpay_order_id = request.form.get('razorpay_order_id', 'dummy_order_id')
    
    cart_items = current_user.cart_items
    if not cart_items:
        return redirect(url_for('home'))
        
    total = sum(item.product.price * item.quantity for item in cart_items)
    
    # Create Order
    new_order = Order(
        user_id=current_user.id,
        total_amount=total,
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        status='Paid'
    )
    db.session.add(new_order)
    
    # Clear Cart
    for item in cart_items:
        db.session.delete(item)
        
    db.session.commit()
    
    return redirect(url_for('order_success', order_id=new_order.id))

@app.route('/order-success/<int:order_id>')
@login_required
def order_success(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        return redirect(url_for('home'))
    return render_template('success.html', order=order)

@app.route('/clear')
@login_required
def clear_cart():
    for item in current_user.cart_items:
        db.session.delete(item)
    db.session.commit()
    return redirect(url_for('home'))

# -----------------------
# Run App
# -----------------------
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        if Product.query.count() == 0:
            db.session.add(Product(name="Milk", price=50, emoji="🥛"))
            db.session.add(Product(name="Bread", price=30, emoji="🍞"))
            db.session.add(Product(name="Eggs (12)", price=80, emoji="🥚"))
            db.session.add(Product(name="Butter", price=55, emoji="🧈"))
            db.session.add(Product(name="Rice (1kg)", price=65, emoji="🍚"))
            db.session.add(Product(name="Apple", price=40, emoji="🍎"))
            db.session.add(Product(name="Biscuits", price=25, emoji="🍪"))
            db.session.add(Product(name="Water Bottle", price=20, emoji="💧"))
            db.session.commit()
    app.run(debug=True)
