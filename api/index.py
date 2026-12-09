#from dotenv import load_dotenv; load_dotenv() #DEV

import base64
import json
import os

# mailjet
from mailjet_rest import Client

mailjet = Client(auth=(os.getenv('MAILJET_KEY'), os.getenv('MAILJET_SECRET')), version='v3.1')

def send_email(from_, to, subject, html):
    return mailjet.send.create(data={
        'Messages': [
            {
                'From': {
                    'Email': from_,
                },
                'To': [{'Email': email} for email in to] if type(to) == list else [{'Email': to}],
                'Subject': subject,
                'HTMLPart': html
            }
        ]
    })

from flask import Flask, jsonify, request, render_template
from flask_limiter import Limiter
from flask_cors import CORS
import uuid

# database

import firebase_admin
from firebase_admin import credentials, firestore


def from_env(name):
    enc = os.getenv(name)
    if enc:
        dec = base64.b64decode(enc).decode()
        conf = json.loads(dec)
        return credentials.Certificate(conf)


credential = from_env('CREDS')
if credential is None:
    raise RuntimeError('The CREDS environment variable is required')

firebase_admin.initialize_app(credential)
db = firestore.client()


class MailDB(object):
    def __init__(self, db):
        self.db = db
    
    # get user
    def get_by_username(self, username: str):
        users = self.db.collection('mail_users').where(
            'username', '==', username
        ).limit(1).stream()
        user = next(users, None)
        return {'ID': user.id, **user.to_dict()} if user else False

    def get_by_key(self, key: str):
        users = self.db.collection('mail_users').where(
            'api_key', '==', key
        ).limit(1).stream()
        user = next(users, None)
        return {'ID': user.id, **user.to_dict()} if user else False
    
    # create user
    def create_user(self, username: str):
        key = str(uuid.uuid4())
        self.db.collection('mail_users').document(str(uuid.uuid4())).set({
            'username': username,
            'api_key': key
        })
        return {'username': username, 'api_key': key}
    
    # verification
    def create_verification_token(self):
        token = str(uuid.uuid4())
        self.db.collection('mail_verified').document(token).set({
            'verified': False
        })
        return token
    
    def check_verification_token(self, token: str):
        verification = self.db.collection('mail_verified').document(token).get()
        if not verification.exists:
            return None
        return bool(verification.to_dict()['verified'])
    
    def set_verification_token(self, token: str, verified: bool):
        verification = self.db.collection('mail_verified').document(token).get()
        if verification.exists:
            verification.reference.update({'verified': verified})
    
    def delete_verification_token(self, token: str):
        self.db.collection('mail_verified').document(token).delete()

mdb = MailDB(db)

# app

app = Flask(__name__)
CORS(app)
ADMIN_KEY = os.getenv('ADMIN_KEY')


limiter = Limiter(
    app=app,
    key_func=lambda: request.json['key'],
    default_limits=[]
)

@app.route('/')
def app_index():
    if (request.args.get('key') == ADMIN_KEY):
        if (username := request.args.get('username')):
            if (user := mdb.get_by_username(username)):
                pass
            else:
                user = mdb.create_user(username)
            return render_template('index.html', logged_in=True, user=user)
        else:
            return 'err: no username provided'
    return render_template('index.html', logged_in=False)

@app.route('/mail/verify')
def app_mail_verify():
    if request.args.get('clicked'):
        check = mdb.check_verification_token(request.args.get('token'))
        if check == None:
            return 'err: invalid token'
        elif check == False:
            mdb.set_verification_token(request.args.get('token'), True)
            return render_template('close.html')
        else:
            return 'already verified'
    else:
        return render_template('click.html', token=request.args['token'])
    return '', 404
    


@app.route('/api/mail/send', methods=['POST'])
@limiter.limit('50 per day')
def api_mail_send():
    if (user := mdb.get_by_key(request.json.get('key'))):
        to = request.json['to']
        if type(to) == str:
            to = to.split(';') # separate emails by semicolom
        subject = request.json['subject']
        html = request.json['html']
        res = send_email(f'{user["username"]}@mailsrv.marcusj.org', to, subject, html) # what
        if res.status_code == 200:
            return jsonify(res.json())
        else:
            return jsonify({'ok': False, 'error': res.text})
    return jsonify({'ok': False, 'error': 'no key'})

@app.route('/api/mail/verify/send', methods=['POST'])
@limiter.limit('100 per day')
def api_mail_verify_send():
    if not (user := mdb.get_by_key(request.json.get('key'))):
        return jsonify({'ok': False, 'error': 'no key'})
    token = mdb.create_verification_token()
    res = send_email(f'verify.{user["username"]}@mailsrv.marcusj.org', request.json['to'], 'Verify your email address', f'<a href="https://mailsrv.marcusj.org/mail/verify?token={token}">Click here to verify</a>')
    if res.status_code == 200:
        return jsonify({'ok': True, 'token': token, 'res': res.json()})
    else:
        return jsonify({'ok': False, 'error': res.json()})

@app.route('/api/mail/verify/check', methods=['POST'])
def api_mail_verify_check():
    if not (user := mdb.get_by_key(request.json.get('key'))):
        return jsonify({'ok': False, 'error': 'no key'})
    verified = mdb.check_verification_token(request.json['token'])
    # ideally i'd like to delete the token after verified=true
    # but id need to make sure the check is done before the delete
    return jsonify({'ok': True, 'verified': verified})