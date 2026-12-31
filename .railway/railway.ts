import {
  bucket,
  defineRailway,
  github,
  postgres,
  project,
  redis,
  ref,
  service,
  type VariableValue,
} from "railway/iac";

const APP_REGION = "us-west2";
const BUCKET_REGION = "iad";
const REPOSITORY = "BobAndrews1003/tippspiel";
const DEPLOY_BRANCH = "release/readiness-audit";

export default defineRailway((ctx) => {
  const database = postgres("Postgres", {
    region: APP_REGION,
  });
  const cache = redis("Redis", {
    region: APP_REGION,
  });
  const media = bucket("puntero-media", {
    region: BUCKET_REGION,
  });

  const commonVariables: Record<string, string | VariableValue> = {
    DEBUG: "0",
    SECRET_KEY: ctx.shared.SECRET_KEY,
    ALLOWED_HOSTS: ctx.shared.ALLOWED_HOSTS,
    CSRF_TRUSTED_ORIGINS: ctx.shared.CSRF_TRUSTED_ORIGINS,
    PUBLIC_BASE_URL: ctx.shared.PUBLIC_BASE_URL,
    DATABASE_URL: database.env.DATABASE_URL,
    DATABASE_CONN_MAX_AGE: "600",
    DATABASE_SSL_REQUIRED: "1",
    REDIS_URL: cache.env.REDIS_URL,
    CACHE_KEY_PREFIX: "puntero-production",
    TRUST_X_FORWARDED_PROTO: "1",
    EMAIL_BACKEND: "anymail.backends.resend.EmailBackend",
    RESEND_API_KEY: ctx.shared.RESEND_API_KEY,
    EMAIL_TIMEOUT: "10",
    DEFAULT_FROM_EMAIL: ctx.shared.DEFAULT_FROM_EMAIL,
    SERVER_EMAIL: ctx.shared.DEFAULT_FROM_EMAIL,
    ACCOUNT_EMAIL_VERIFICATION: "mandatory",
    ACCOUNT_EMAIL_NOTIFICATIONS: "1",
    ACCOUNT_RETENTION_NOTICES_ENABLED: "0",
    TIP_REMINDERS_ENABLED: "0",
    LIGAPRO_SYNC_ENABLED: "0",
    LIGAPRO_SYNC_TOURNAMENT: "LigaPro 2027",
    LEGAL_PAGES_ENABLED: "0",
    LEGAL_REVIEW_CONFIRMED: "0",
    GROUP_PLANS_ENABLED: "0",
    GROUP_PLAN_LIMITS_ENABLED: "0",
    DATA_UPLOAD_MAX_NUMBER_FILES: "5",
    DATA_UPLOAD_MAX_NUMBER_FIELDS: "1000",
    LOG_LEVEL: "INFO",
  };

  const source = github(REPOSITORY, {
    branch: DEPLOY_BRANCH,
  });

  const web = service("web", {
    source,
    replicas: { [APP_REGION]: 1 },
    build: {
      builder: "RAILPACK",
    },
    deploy: {
      startCommand: "bin/start_web.sh",
      preDeployCommand: [
        [
          "python manage.py check --deploy --fail-level ERROR",
          "python manage.py migrate --noinput",
          "python manage.py import_ligapro_2027 --apply",
        ].join(" && "),
      ],
      healthcheckPath: "/health/",
      healthcheckTimeout: 300,
      restartPolicyType: "ALWAYS",
    },
    env: {
      ...commonVariables,
      WEB_CONCURRENCY: "2",
      GUNICORN_TIMEOUT: "30",
      MEDIA_STORAGE_BACKEND: "s3",
      MEDIA_S3_BUCKET_NAME: ref(media, "BUCKET"),
      MEDIA_S3_ACCESS_KEY_ID: ref(media, "ACCESS_KEY_ID"),
      MEDIA_S3_SECRET_ACCESS_KEY: ref(
        media,
        "SECRET_ACCESS_KEY",
      ),
      MEDIA_S3_REGION_NAME: ref(media, "REGION"),
      MEDIA_S3_ENDPOINT_URL: ref(media, "ENDPOINT"),
      MEDIA_S3_ADDRESSING_STYLE: "virtual",
      MEDIA_S3_QUERYSTRING_EXPIRE: "3600",
    },
  });

  const worker = service("standing-worker", {
    source,
    replicas: { [APP_REGION]: 1 },
    build: {
      builder: "RAILPACK",
    },
    deploy: {
      startCommand: "bin/start_standing_worker.sh",
      restartPolicyType: "ALWAYS",
    },
    env: {
      ...commonVariables,
      MIGRATION_WAIT_SECONDS: "5",
      MIGRATION_WAIT_ATTEMPTS: "60",
      STANDING_JOB_BATCH_SIZE: "10",
      STANDING_JOB_POLL_SECONDS: "2",
      STANDING_JOB_STALE_MINUTES: "60",
      TIP_REMINDER_LEAD_HOURS: "24",
      TIP_REMINDER_POLL_SECONDS: "300",
      ACCOUNT_RETENTION_FIRST_NOTICE_DAYS: "30",
      ACCOUNT_RETENTION_FINAL_NOTICE_DAYS: "7",
      ACCOUNT_RETENTION_NOTICE_BATCH_SIZE: "100",
      ACCOUNT_RETENTION_NOTICE_POLL_SECONDS: "86400",
      ACCOUNT_RETENTION_NOTICE_CLAIM_STALE_MINUTES: "60",
      LIGAPRO_SCHEDULE_SYNC_ENABLED: "1",
      LIGAPRO_SYNC_LIVE_SECONDS: "120",
      LIGAPRO_SYNC_IDLE_SECONDS: "21600",
    },
  });

  return project("Puntero", {
    resources: [
      web,
      worker,
      database,
      cache,
      media,
    ],
  });
});
