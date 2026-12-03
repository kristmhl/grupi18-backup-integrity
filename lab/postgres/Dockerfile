# PostgreSQL 16 + pgBackRest (nuk vjen në imazhin zyrtar)
FROM postgres:16-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends pgbackrest \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /var/lib/pgbackrest /etc/pgbackrest \
 && chown -R postgres:postgres /var/lib/pgbackrest

COPY pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
