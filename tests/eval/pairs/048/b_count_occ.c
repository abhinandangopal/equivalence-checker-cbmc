int count_occ(int a[], int n, int x)
{
  int c = 0;
  int i;
  for (i = 0; n > i; i++)
  {
    if (x == a[i])
      c++;
  }

  return c;
}


