FROM nginx:alpine

COPY index.html app.js floorplan.svg floorplan-flat.svg style.css /usr/share/nginx/html/

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]

