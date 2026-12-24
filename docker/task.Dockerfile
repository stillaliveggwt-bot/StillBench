# One image per bug: the files of the commit before the fix as a single new commit, then the dependencies of that day.
ARG BASE
FROM ${BASE}
RUN --mount=type=bind,source=base.tar,target=/ctx/base.tar \
    tar -xf /ctx/base.tar -C /work && git init -q && printf '* -filter -ident -text\n' > .git/info/attributes \
 && git add -A -f && git -c gc.auto=0 -c maintenance.auto=false commit -q --no-verify -m "Import source" && git repack -a -d -q
# Only the gate given as HTTPS_PROXY leads out: no other name can be looked up while the packages are installed.
USER root
RUN cp /etc/nsswitch.conf /etc/nsswitch.keep && sed -i "s/^hosts:.*/hosts: files/" /etc/nsswitch.conf
USER dev
RUN --mount=type=bind,source=spec.json,target=/ctx/spec.json --mount=type=bind,source=install.py,target=/ctx/install.py \
    --mount=type=bind,from=pilot-uv,source=/usr/local/bin/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/ctx/cache,uid=1000,gid=1000,id=pilot-uv-cache \
    /usr/local/bin/python3 /ctx/install.py /ctx/spec.json \
 && git status --porcelain --untracked-files=all | sed -n 's/^?? /\//p' | sed 's/"//g' >> .git/info/exclude && git checkout -q -- .
USER root
RUN mv /etc/nsswitch.keep /etc/nsswitch.conf
USER dev
