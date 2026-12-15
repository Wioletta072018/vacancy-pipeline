ARG POSTGRES_IMAGE=postgres:17
ARG BACKUP_RCLONE_IMAGE=rclone/rclone:1.76.0

FROM ${BACKUP_RCLONE_IMAGE} AS rclone

FROM ${POSTGRES_IMAGE}
COPY --from=rclone /usr/local/bin/rclone /usr/local/bin/rclone
COPY --from=rclone /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/rclone-ca-certificates.crt
ENV SSL_CERT_FILE=/etc/ssl/certs/rclone-ca-certificates.crt
RUN rclone version

COPY lib.sh backup.sh offsite.sh fetch.sh restore.sh healthcheck.sh /scripts/
ENTRYPOINT ["/bin/bash", "/scripts/backup.sh"]
