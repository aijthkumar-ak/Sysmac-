# WORKFORCE — AWS Cloud Edition

Flask + SQLite employee-management starter prepared for deployment on a single AWS EC2 Ubuntu server.

## Included features
- Separate Admin and Employee login.
- Admin can create employees and activate/deactivate accounts.
- Admin can view employee attendance and the last location voluntarily shared by each employee.
- Admin can approve/reject leave requests.
- Employees can check in/out, apply for leave and share their current browser location.
- Employee passwords are stored as hashes.
- `/health` endpoint for server health checks.

## Important limitations
- Location is **not continuous background tracking**. An employee must press the location-sharing button and grant browser permission. The browser normally requires HTTPS.
- Late and SOS dashboard counters remain placeholders until company shift rules and SOS workflow are specified.
- SQLite is suitable for a small, single-server initial deployment. For a larger multi-server company deployment, migrate to managed PostgreSQL (for example Amazon RDS) before scaling horizontally.
- This is a starter application, not a complete enterprise HR/security product. Add CSRF protection, audit logs, backups, retention rules and employee notices before real company use.

## Run locally
1. Install Python 3.10+.
2. Open a terminal in this folder.
3. Create and activate a virtual environment:
   - Windows: `python -m venv .venv` then `.venv\\Scripts\\activate`
   - Ubuntu/macOS: `python3 -m venv .venv` then `source .venv/bin/activate`
4. Install: `pip install -r requirements.txt`
5. Set `SECRET_KEY`, `ADMIN_ID`, and `ADMIN_PASSWORD` environment variables. For local testing, if not set, the demo admin is `ADMIN001` / `Admin@123`.
6. Start: `python app.py`
7. Open `http://127.0.0.1:5000`.

## Deploy to AWS EC2 (Ubuntu 24.04)

### 1. Create the server
1. In AWS Console, open EC2 and launch an Ubuntu Server 24.04 LTS instance.
2. Choose an instance size based on current AWS pricing and expected usage. Do not assume it is free; check the estimate before launching.
3. Create/choose an EBS volume for persistent data. The database must live on persistent storage, not a temporary folder.
4. In the Security Group, allow:
   - SSH TCP 22 only from your own public IP.
   - HTTP TCP 80 from `0.0.0.0/0` and `::/0`.
   - HTTPS TCP 443 from `0.0.0.0/0` and `::/0`.
   - Do not expose Gunicorn port 8000 publicly.
5. Allocate and associate an Elastic IP if you need a stable server IP. Elastic IP and other AWS resources may incur charges; review billing.

### 2. Connect and install packages
Connect with your EC2 SSH key, then run:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-venv python3-pip nginx git
sudo mkdir -p /opt/workforce /var/lib/workforce
sudo chown -R "$USER":"$USER" /opt/workforce
sudo chown -R www-data:www-data /var/lib/workforce
```

Upload/extract this project into `/opt/workforce` so that `/opt/workforce/app.py` exists. Example, if the ZIP is in your home directory:

```bash
unzip WORKFORCE_AWS_Cloud_Project.zip
cp -a WORKFORCE/. /opt/workforce/
```

### 3. Install Python dependencies and configure secrets

```bash
cd /opt/workforce
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
sudo nano /etc/workforce.env
```

Put these values in `/etc/workforce.env` (replace the example values with long unique secrets):

```ini
FLASK_ENV=production
SECRET_KEY=REPLACE_WITH_A_LONG_RANDOM_SECRET
ADMIN_ID=ADMIN001
ADMIN_PASSWORD=REPLACE_WITH_A_STRONG_UNIQUE_PASSWORD
DATABASE_PATH=/var/lib/workforce/workforce.db
APP_TIMEZONE=Asia/Kolkata
```

Generate a secret with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`.

Secure the file:

```bash
sudo chown root:root /etc/workforce.env
sudo chmod 600 /etc/workforce.env
sudo chown -R www-data:www-data /var/lib/workforce
```

### 4. Configure the system service
Copy `deploy/workforce.service` to `/etc/systemd/system/workforce.service`. If your Ubuntu account is not `ubuntu`, edit the `User` and `Group` values in that file. Then run:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now workforce
sudo systemctl status workforce
```

Check logs with `sudo journalctl -u workforce -n 100 --no-pager`.

### 5. Configure Nginx and HTTPS
1. Point your domain's DNS A record to the EC2 Elastic IP.
2. Copy `deploy/nginx-workforce.conf` to `/etc/nginx/sites-available/workforce`.
3. Replace `YOUR_DOMAIN` with your domain name. If you do not own a domain yet, use the EC2 public IP for temporary HTTP testing; browser location sharing generally needs HTTPS, so a domain and TLS certificate are needed for that feature.
4. Enable and test Nginx:

```bash
sudo ln -s /etc/nginx/sites-available/workforce /etc/nginx/sites-enabled/workforce
sudo nginx -t
sudo systemctl reload nginx
```

5. For a domain, install Certbot and request HTTPS:

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d YOUR_DOMAIN
```

After HTTPS is active, open `https://YOUR_DOMAIN`.

## Database backup
The live database is `/var/lib/workforce/workforce.db`. Back it up regularly to a secure location (preferably encrypted S3 with restricted access). Do not delete the EBS data volume when terminating/replacing an EC2 instance. Test restoring backups before relying on them.

## Admin login
Use the `ADMIN_ID` and `ADMIN_PASSWORD` values from `/etc/workforce.env`. In production the app refuses to start if `SECRET_KEY` or `ADMIN_PASSWORD` is missing. Never commit the env file or share the admin password.
