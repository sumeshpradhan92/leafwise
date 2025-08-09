import os
import sqlite3
import uuid
import google.generativeai as genai
from flask import Flask, render_template, request, redirect, url_for, session, g
from dotenv import load_dotenv
from database import init_db, add_user, get_user, add_history, get_history, delete_history_item, get_user_by_email, verify_user
from werkzeug.security import generate_password_hash, check_password_hash
from PIL import Image
from flask_mail import Mail, Message
from itsdangerous import URLSafeTimedSerializer
from flask import flash, get_flashed_messages
import re  # Import the regex library


# Load environment variables
load_dotenv()
API_KEY = os.getenv("GOOGLE_API_KEY")
genai.configure(api_key=API_KEY)

app = Flask(__name__)
app.secret_key = os.urandom(24) # Secret key for sessions
app.config['UPLOAD_FOLDER'] = 'static/uploads'

# Initialize the database on startup
init_db()

# Models
flash_model = genai.GenerativeModel('gemini-2.0-flash')

# Middleware to check for user login status and history count
@app.before_request
def check_login_and_history():
    g.user = None
    g.history_count = 0
    if 'user_id' in session:
        conn = sqlite3.connect('database.db')
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ?", (session['user_id'],))
        g.user = cursor.fetchone()
        cursor.execute("SELECT COUNT(*) FROM history WHERE user_id = ?", (session['user_id'],))
        g.history_count = cursor.fetchone()[0]
        conn.close()
    else:
        # For non-logged-in users, use a session-based counter for free trials
        if 'free_count' not in session:
            session['free_count'] = 0
        g.history_count = session['free_count']

# Function to get Gemini AI response
def get_plant_identification(image_path):
    try:
        image = Image.open(image_path)
        prompt = """
        You are a highly trained botanist and plant identification AI. Your task is to accurately identify a plant from an image. The user will upload an image of a plant part (leaf, flower, stem, fruit, or the whole plant).

        **Instructions for Response:**
        1.  **Strictly Professional:** If you are highly confident in the identification, provide the details as requested.
        2.  **No Hallucinations:** If you cannot confidently identify the plant, you MUST NOT provide a false identification.
        3.  **Detailed Output:** When identified, your response must be structured exactly as follows:
            * **Scientific Name:** [Scientific name of the plant, e.g., Mangifera indica]
            * **Common Names (India):** [List of common names in India, e.g., Aam, Mango]
            * **Description:** [A brief, two-to-three-sentence description of the plant, its key features, and significance for students or botanists. Be concise and informative.]
        4.  **Handling Unidentified Plants:** If you are unable to identify the plant, your response must be structured exactly as follows:
            * **Status:** Cannot be accurately identified.
            * **Reason:** The image quality or plant part is insufficient for a confident identification.
            * **Possible Guesses:** [Provide a list of 1-3 similar or plausible plants based on visible features. This is a guess, not a confirmation. For example: "Could be from the family Rosaceae based on the leaf structure. Potential guesses: Rose, Apple."]

        Ensure your response adheres to this format for easy parsing.
        """
        response = flash_model.generate_content([prompt, image])
        return response.text
    except Exception as e:
        print(f"Error calling Gemini API: {e}")
        return "An error occurred during identification."

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/upload', methods=['POST'])
def upload_file():
    # Check for login and free trial count
    if g.user is None and session.get('free_count', 0) >= 3:
        flash("You have used your 3 free searches. Please log in to continue.", 'error')
        return redirect(url_for('login'))

    if 'file' not in request.files:
        flash("No file part in the request.", 'error')
        return redirect(request.url)
    
    file = request.files['file']
    if file.filename == '':
        flash("No selected file.", 'error')
        return redirect(request.url)
    
    if file:
        # Secure filename and save it
        filename = str(uuid.uuid4()) + os.path.splitext(file.filename)[1]
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)

        # Get AI identification
        ai_result = get_plant_identification(filepath)
        print("--- Raw AI Response ---")
        print(ai_result)
        print("-----------------------")

        # Initialize variables for parsing
        scientific_name = "N/A"
        common_names = "N/A"
        description = "N/A"
        status = "Identified"
        reason = "N/A"
        guesses = "N/A"
        
        # Check for the "Cannot be identified" case first
        if "Cannot be accurately identified" in ai_result:
            status = "Cannot be accurately identified"
            reason_match = re.search(r'Reason:\s*(.*)', ai_result, re.IGNORECASE)
            if reason_match:
                reason = reason_match.group(1).strip()
            
            guesses_match = re.search(r'Possible Guesses:\s*(.*)', ai_result, re.IGNORECASE)
            if guesses_match:
                guesses = guesses_match.group(1).strip()
        else:
            # Use regex to find and extract the data
            sci_name_match = re.search(r'Scientific Name:\s*(.*)', ai_result, re.IGNORECASE)
            if sci_name_match:
                scientific_name = sci_name_match.group(1).strip()

            common_names_match = re.search(r'Common Names \(India\):\s*(.*)', ai_result, re.IGNORECASE)
            if common_names_match:
                common_names = common_names_match.group(1).strip()

            description_match = re.search(r'Description:\s*(.*)', ai_result, re.IGNORECASE)
            if description_match:
                description = description_match.group(1).strip()

        # Save to history
        if g.user:
            # This is where you would update your database to save description, reason, and guesses
            # For now, we will stick to the original schema to avoid errors.
            add_history(g.user[0], f'/static/uploads/{filename}', scientific_name, common_names, status)
        else:
            session['free_count'] = session.get('free_count', 0) + 1

        return render_template('result.html', 
                               filepath=f'/static/uploads/{filename}', 
                               scientific_name=scientific_name, 
                               common_names=common_names, 
                               description=description,
                               status=status,
                               reason=reason,
                               guesses=guesses)
    
    return redirect(request.url)

def send_verification_email(user_email, username, user_id):
    token = serializer.dumps(str(user_id), salt='email-confirm-salt')
    link = url_for('confirm_email', token=token, _external=True)

    # Render the HTML template with the user-specific data
    html_body = render_template('verification_email.html', link=link, username=username)
    
    msg = Message(subject="LeafWise Account Verification",
                  sender=app.config['MAIL_DEFAULT_SENDER'],
                  recipients=[user_email])
    
    # Set the email body to be the HTML content
    msg.html = html_body
    
    # You can still provide a plain text body for clients that don't support HTML
    msg.body = f"Hi {username},\n\nPlease click the link to verify your LeafWise account: {link}"
    
    mail.send(msg)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        college = request.form['college']
        password = request.form['password']
        confirm_password = request.form['confirm_password']

        if password != confirm_password:
            flash("Passwords do not match!", 'error')
            return redirect(url_for('register'))

        hashed_password = generate_password_hash(password, method='pbkdf2:sha256')
        
        if add_user(username, email, college, hashed_password):
            user = get_user_by_email(email)
            # Pass the username to the email function
            send_verification_email(email, username, user[0]) 
            flash("Registration successful! Please check your email to verify your account.", 'success')
            return redirect(url_for('login'))
        else:
            flash("Username or email already exists!", 'error')
            return redirect(url_for('register'))
    return render_template('register.html')

@app.route('/confirm_email/<token>')
def confirm_email(token):
    try:
        user_id = serializer.loads(token, salt='email-confirm-salt', max_age=3600) # 1 hour expiration
        verify_user(int(user_id))
        flash("Your account has been successfully verified! You can now log in.", 'success')
    except Exception as e:
        flash("The verification link is invalid or has expired.", 'error')
    return redirect(url_for('login'))

    
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = get_user(username)
        
        if user and check_password_hash(user[4], password):
            if user[5]: # Check if the user is verified
                session['user_id'] = user[0]
                if 'free_count' in session:
                    del session['free_count']
                flash("Login successful!", 'success')
                return redirect(url_for('home'))
            else:
                flash("Your account has not been verified. Please check your email.", 'error')
                return redirect(url_for('login'))
        else:
            flash("Invalid credentials", 'error')
            return redirect(url_for('login'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    return redirect(url_for('home'))

@app.route('/history')
def history():
    if not g.user:
        return redirect(url_for('login'))
    
    history_items = get_history(g.user[0])
    return render_template('history.html', history=history_items)

@app.route('/delete_history/<int:item_id>', methods=['POST'])
def delete_history(item_id):
    if not g.user:
        return redirect(url_for('login'))
    
    delete_history_item(item_id, g.user[0])
    return redirect(url_for('history'))

# Flask-Mail configuration
app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT'))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS').lower() in ('true', '1', 't')
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_DEFAULT_SENDER')

mail = Mail(app)
serializer = URLSafeTimedSerializer(app.secret_key)

if __name__ == '__main__':
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    app.run(debug=True, port=5000)