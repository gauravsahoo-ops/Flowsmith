pipeline {
    agent {
        label 'docker-jenkingsagent'
    }

    options {
        buildDiscarder(logRotator(numToKeepStr: '20'))
        disableConcurrentBuilds()
        timestamps()
    }

    triggers {
        // Automatically check Bitbucket every 2 minutes for new commits
        pollSCM('H/2 * * * *')
    }

    environment {
        // Manage SSH credentials safely via Jenkins Credentials Manager
        SSH_CRED_ID = 'flowsmith_ssh_key_user'
        // Non-secret bootstrap identity. The password comes from the Jenkins
        // credential `flowsmith_superadmin_password` on every deployment.
        SUPERADMIN_EMAIL = 'superadmin@flowsmith.local'
    }

    stages {
        stage('Checkout') {
            when {
				branch 'staging'
			}
            steps {
                checkout scm
            }
        }

        stage('Set Environment') {
            steps {
                script {
                    switch(env.BRANCH_NAME) {
                        case 'staging':
                            env.ENVIRONMENT  = 'STAGING'
                            env.COMPOSE_FILE = 'docker-compose.staging.yml'
                            env.REMOTE_HOST  = env.FLOWSMITH_HOST
                            env.REMOTE_USER  = env.FLOWSMITH_SSHUSER
                            env.BASE_PATH    = env.FLOWSMITH_PATH
                            break
                        case 'main':
                            env.ENVIRONMENT  = 'PRODUCTION'
                            env.COMPOSE_FILE = 'docker-compose.yml'
                            env.REMOTE_HOST  = env.FLOWSMITH_PROD_HOST ?: env.FLOWSMITH_HOST
                            env.REMOTE_USER  = env.FLOWSMITH_PROD_SSHUSER ?: env.FLOWSMITH_SSHUSER
                            env.BASE_PATH    = env.FLOWSMITH_PROD_PATH ?: env.FLOWSMITH_PATH
                            break
                        default:
                            error("Unsupported branch: ${env.BRANCH_NAME}")
                    }

                }
            }
        }



        stage('Sync Platform Secrets') {
            steps {
                script {
                    // Prefer the Jenkins secret. Support both Secret text and
                    // Username/password so the credential kind cannot block a
                    // deployment. If neither exists, the host generates and
                    // preserves a random bootstrap password in secrets/.
                    def superadminPassword = ''
                    try {
                        withCredentials([
                            string(credentialsId: 'flowsmith_superadmin_password', variable: 'SA_PASSWORD')
                        ]) {
                            superadminPassword = env.SA_PASSWORD ?: ''
                        }
                        echo 'Using Jenkins Secret text credential for the platform superadmin.'
                    } catch (stringCredentialError) {
                        try {
                            withCredentials([
                                usernamePassword(
                                    credentialsId: 'flowsmith_superadmin_password',
                                    usernameVariable: 'SA_USER',
                                    passwordVariable: 'SA_PASSWORD'
                                )
                            ]) {
                                superadminPassword = env.SA_PASSWORD ?: ''
                            }
                            echo 'Using Jenkins username/password credential for the platform superadmin.'
                        } catch (passwordCredentialError) {
                            echo 'WARNING: Jenkins credential flowsmith_superadmin_password not found; the host will preserve or generate one.'
                        }
                    }

                    sshagent([env.SSH_CRED_ID]) {
                        if (superadminPassword?.trim()) {
                            withEnv(["SA_BOOTSTRAP_PASSWORD=${superadminPassword}"]) {
                                sh '''
                                set -euo pipefail
                                printf 'SUPERADMIN_EMAIL=%s\nSUPERADMIN_PASSWORD=%s\nALLOW_SELF_SERVICE_REGISTRATION=false\n' \
                                    "${SUPERADMIN_EMAIL}" "${SA_BOOTSTRAP_PASSWORD}" |
                                ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                                    "umask 077; cat > '${BASE_PATH}/secrets/superadmin.env'"
                                '''
                            }
                        }

                        sh '''
                        set -euo pipefail
                        ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                            "BASE_PATH='${BASE_PATH}' SUPERADMIN_EMAIL='${SUPERADMIN_EMAIL}' bash -s" <<'REMOTE'
set -euo pipefail
secret="$BASE_PATH/secrets/superadmin.env"
mkdir -p "$BASE_PATH/secrets"
if [ ! -s "$secret" ] || ! grep -Eq '^SUPERADMIN_PASSWORD=.{12,}' "$secret"; then
    umask 077
    generated="$(openssl rand -hex 32)"
    printf 'SUPERADMIN_EMAIL=%s\nSUPERADMIN_PASSWORD=%s\nALLOW_SELF_SERVICE_REGISTRATION=false\n' \
        "${SUPERADMIN_EMAIL}" "$generated" > "$secret"
    echo "Generated a new platform superadmin password in $secret"
    echo "Retrieve it as the deployment user; it is not printed in this log."
fi
# Older builds wrote an unquoted SUPERADMIN_NAME with a space, which shell
# sourcing rejects. The display name is not needed in the env file.
sed -i '/^SUPERADMIN_NAME=/d' "$secret"
chmod 600 "$secret"
REMOTE
                        '''
                    }
                }
            }
        }

        stage('Deploy & Launch Container') {
            steps {
                sshagent([env.SSH_CRED_ID]) {
                    // StrictHostKeyChecking=accept-new trusts a host on first
                    // contact and rejects a changed key afterwards. For a
                    // regulated deployment, pin the host key with a Jenkins
                    // known_hosts credential and switch to =yes.
                    // 1. Ensure release directories exist on remote host
                    sh '''
                    set -euo pipefail
                    ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                        "mkdir -p '${BASE_PATH}' '${BASE_PATH}/backups' '${BASE_PATH}/secrets'"
                    '''

                    // 2. Rsync app code and compose files to release folder without
                    // clobbering host-local env, backups, secrets, or credential files.
                    sh '''
                    set -euo pipefail
                    rsync -az --delete \
                        --exclude='__pycache__' \
                        --exclude='*.pyc' \
                        --exclude='.git' \
                        --exclude='.venv' \
                        --exclude='frontend/node_modules' \
                        --exclude='.env*' \
                        --exclude='backend/.env*' \
                        --exclude='hubspot.config.local.yml' \
                        --exclude='backups' \
                        --exclude='secrets' \
                        --exclude='deployment_requirements.md' \
                        --exclude='Jenkinsfile' \
                        -e "ssh -o StrictHostKeyChecking=accept-new" \
                        ./ \
                        "${REMOTE_USER}@${REMOTE_HOST}:${BASE_PATH}/"
                    '''

                    // 3. Run migrations, recreate app/worker, verify health/readyz, and prune old images
                    sh '''
                    set -euo pipefail
                    ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                        "BASE_PATH='${BASE_PATH}' COMPOSE_FILE='${COMPOSE_FILE}' bash -s" <<'EOF'
set -euo pipefail
cd "$BASE_PATH"

# Export the Jenkins-managed bootstrap credentials. Shell environment wins
# over the host .env, so rotating the Jenkins secret is enough.
if [ -s secrets/superadmin.env ]; then
    set -a
    . secrets/superadmin.env
    set +a
else
    echo "ERROR: missing secrets/superadmin.env; configure the Jenkins credential flowsmith_superadmin_password"
    exit 1
fi

# Persist the bootstrap values in the host .env as well. Docker restarts and
# troubleshooting commands then keep working even without this shell.
upsert_env() {
    key="$1"
    value="$2"
    file="$3"
    if grep -q "^${key}=" "$file"; then
        awk -v key="$key" -v value="$value" '
            BEGIN { FS=OFS="=" }
            $1 == key { print key "=" value; next }
            { print }
        ' "$file" > "${file}.tmp"
        mv "${file}.tmp" "$file"
    else
        printf '%s=%s\n' "$key" "$value" >> "$file"
    fi
}
touch .env
upsert_env SUPERADMIN_EMAIL "$SUPERADMIN_EMAIL" .env
upsert_env SUPERADMIN_PASSWORD "$SUPERADMIN_PASSWORD" .env
upsert_env ALLOW_SELF_SERVICE_REGISTRATION "false" .env

docker compose -f "$COMPOSE_FILE" up -d postgres redis
docker compose -f "$COMPOSE_FILE" up --build --exit-code-from migrate migrate
docker compose -f "$COMPOSE_FILE" up -d --build --force-recreate app worker

APP_PORT_VAL="${APP_PORT:-8000}"
for i in $(seq 1 90); do
    if curl -sf -m 5 "http://127.0.0.1:${APP_PORT_VAL}/api/health" >/dev/null \
       && curl -sf -m 5 "http://127.0.0.1:${APP_PORT_VAL}/api/readyz" >/dev/null; then
        echo "Flowsmith health/readyz verification passed (attempt ${i}/90)."
        break
    fi
    if [ "$i" -eq 90 ]; then
        echo "ERROR: Flowsmith failed health/readyz verification after deploy"
        echo "health: $(curl -sS -m 5 "http://127.0.0.1:${APP_PORT_VAL}/api/health" 2>&1 || true)"
        echo "readyz: $(curl -sS -m 5 "http://127.0.0.1:${APP_PORT_VAL}/api/readyz" 2>&1 || true)"
        docker compose -f "$COMPOSE_FILE" logs --tail=80 app worker
        exit 1
    fi
    sleep 2
done

# Publish approved connector releases from the deployed code version so
# opt-in update notices appear without changing existing installations/pins.
echo "Publishing approved connector releases..."
docker compose -f "$COMPOSE_FILE" exec -T app \
    python -m app.scripts.publish_releases

docker image prune -f
EOF
                    '''
                }
            }
        }
    }

    post {
        success { echo "Deployment successful." }
        failure { echo "Deployment failed." }
        always  { cleanWs() }
    }
}