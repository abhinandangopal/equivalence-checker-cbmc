int count_pos(int a[], int n)
{
  int c = 0;
  int i;
  for (i = 0; i < n; i++)
  {
    if (!(a[i] > 0))
    {
    }
    else
      c = c + 1;
  }

  return c;
}


