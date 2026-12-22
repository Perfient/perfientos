FROM eclipse-temurin:21-jre-alpine

RUN apk add --no-cache python3 wget && mkdir -p /opt/mustang /app
WORKDIR /app

# Stage Mustangproject CLI JAR offline into /opt/mustang/Mustang-CLI.jar when building air-gapped images.
# If absent, services/mustang/server.py transparently reports jar_available=false so API falls back
# to the built-in offline EN 16931 / BR-DE XML validator.
COPY services/mustang/server.py /app/server.py

ENV MUSTANG_JAR=/opt/mustang/Mustang-CLI.jar MUSTANG_PORT=8085 BOOKKEEPER_OFFLINE_ONLY=1
EXPOSE 8085
CMD ["python3", "/app/server.py"]
