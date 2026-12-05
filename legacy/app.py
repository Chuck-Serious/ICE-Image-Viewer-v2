from flask import Flask, render_template, request, redirect, url_for, send_from_directory, session
import os
import subprocess
import json
import time # Neu , um die Bilder nach Barbeitung nicht aus dem cloudflare cache zu kriegen, sondern neu.
import secrets
import logging

from logging.handlers import RotatingFileHandler

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)  # Generiert einen zufälligen 32-stelligen Hex-Schlüssel

# Logging-Konfiguration
logging.basicConfig(level=logging.INFO)
app.logger.setLevel(logging.INFO)

IMAGE_DIR = '/app/images'

def get_subdirectories(directory):
    return sorted([d for d in os.listdir(directory) if os.path.isdir(os.path.join(directory, d))])

def get_image_list(directory):
    image_list = [f for f in os.listdir(directory) if os.path.isfile(os.path.join(directory, f)) and f.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp'))]
    return sorted(image_list)

def get_exif_data(image_path):
    result = subprocess.run(
        ['exiftool', '-s', '-Filename', '-Orientation', '-ExifImageWidth', '-ExifImageHeight', '-CreateDate', image_path],
        capture_output=True, text=True
    )
    exif_data = {}
    for line in result.stdout.splitlines():
        print(f'line')
        if 'FileName' in line:
            exif_data['FileName'] = line.split(':', 1)[1].strip()
        elif 'Orientation' in line:
            exif_data['Orientation'] = line.split(':', 1)[1].strip()
        elif 'ExifImageWidth' in line:
            exif_data['ImageWidth'] = line.split(':', 1)[1].strip()
        elif 'ExifImageHeight' in line:
            exif_data['ImageHeight'] = line.split(':', 1)[1].strip()
        elif 'CreateDate' in line:
            exif_data['CreateDate'] = line.split(':', 1)[1].strip()
    return exif_data

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static'), 'favicon.ico', mimetype='image/vnd.microsoft.icon')

@app.route('/')
def index():
    subdirectories = get_subdirectories(IMAGE_DIR)
    if not subdirectories:
        return "No subdirectories found."
    return render_template('index.html', subdirectories=subdirectories, image_list=[], current_directory='', parent_directory='', get_image_list=get_image_list, IMAGE_DIR=IMAGE_DIR, os=os)

@app.route('/<path:subdirectory>')
def navigate(subdirectory):
    new_image_dir = os.path.join(IMAGE_DIR, subdirectory)
    subdirectories = get_subdirectories(new_image_dir)
    image_list = get_image_list(new_image_dir) if not subdirectories else []
    parent_directory = '/' if not subdirectory else os.path.dirname(subdirectory)
    return render_template('index.html', subdirectories=subdirectories, image_list=image_list, current_directory=subdirectory, parent_directory=parent_directory, get_image_list=get_image_list, IMAGE_DIR=new_image_dir, os=os)

@app.route('/view_directory/<path:subdirectory>')
def view_directory(subdirectory):
    new_image_dir = os.path.join(IMAGE_DIR, subdirectory)
    image_list = get_image_list(new_image_dir)
    total_images = len(image_list)
    if not image_list:
        return "No images found in the selected directory (1)."
    first_image = image_list[0]
    app.logger.info(f"def view_directory(subdirectory) hat folgendes generiert: {subdirectory} und  {first_image}")
    return redirect(url_for('view_image', subdirectory=subdirectory, image=first_image))

@app.route('/view/<path:subdirectory>/<image>')
def view_image(subdirectory, image):
    app.logger.info(f"def view_image(subdirectory, image) wurde aufgerufen mit subdirectory: {subdirectory} und image: {image}.")
    new_image_dir = os.path.join(IMAGE_DIR, subdirectory)
    image_list = get_image_list(new_image_dir)
    if not image_list:
        return "No images found in the selected directory (2)."
    if image not in image_list:
        return "Image not found."
    index = image_list.index(image)
    prev_image = image_list[index - 1] if index > 0 else None
    next_image = image_list[index + 1] if index < len(image_list) - 1 else None
    image_path = os.path.join(new_image_dir, image)
    exif_data = get_exif_data(image_path)
    total_images = len(image_list)
    # Neu ist cache-buster hinzugekommen, damit das gedrehte Bild neu in den cloudflares cache gelesen wird, siehe auch Änderung in view.htm
    if 'cache_buster' not in session:
        cache_buster = int(time.time())
        session['cache_buster'] = cache_buster
    else:
        cache_buster = session['cache_buster']
    return render_template('view.html', image=image, prev_image=prev_image, next_image=next_image, exif_data=exif_data, subdirectory=subdirectory, total_images=total_images, current_index=index + 1, image_list=image_list, cache_buster=cache_buster)

@app.route('/rotate/<path:subdirectory>/<image>/<orientation>')
def rotate_image(subdirectory, image, orientation):
    image_path = os.path.join(IMAGE_DIR, subdirectory, image)
    if orientation == 'normal':
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation=Horizontal (normal)', image_path])
    elif orientation == 'cw90':
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation=Rotate 90 CW', image_path])
    elif orientation == 'cw180':
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation=Rotate 180', image_path])
    elif orientation == 'cw270':
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation=Rotate 270 CW', image_path])
    # return redirect(url_for('view_image', subdirectory=subdirectory, image=image))
    # Neu ist cache-buster hinzugekommen, damit das gedrehte Bild neu in den cloudflares cache gelesen wird, siehe auch Änderung in view.html
    cache_buster = int(time.time())
    session['cache_buster'] = cache_buster
    return redirect(url_for('view_image', subdirectory=subdirectory, image=image, cache_buster=cache_buster))

# @app.route('/images/<path:subdirectory>/<image>')
# def serve_image(subdirectory, image):
#     return send_from_directory(os.path.join(IMAGE_DIR, subdirectory), image)

@app.route('/images/<path:subdirectory>/<image>')
def serve_image(subdirectory, image):
    response = send_from_directory(os.path.join(IMAGE_DIR, subdirectory), image)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)

